"""The comparison itself must be right, or its numbers mean nothing. No model is called here."""

import asyncio
import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from evals import compare, metrics, runs
from evals.faults import FaultyModel
from evals.invoices import dataset, make

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "baselines.json").read_text())
ROOT = Path(__file__).parent.parent


class Crash(FaultyModel):
    """Right answers, except that one kind of answer raises an error or takes long."""

    breaks: str = ""
    text: str = "bad output"
    delay: float = 0

    async def _agenerate(self, *args, **kwargs):
        if self.breaks in self.tool_names:
            await asyncio.sleep(self.delay)
            if not self.delay:
                raise ValueError(self.text)
        return self._generate(*args, **kwargs)


def broken(kind="bank_changed", approve=False, **how):
    sample = make(kind, random.Random(5), 600)
    model, _ = FaultyModel.plan(sample, None, random.Random(1))
    return sample, Crash(answers={**model.answers, "Verdict": {"approve": approve}}, **how)


async def check(sample, model, **more):
    rows = []
    await compare.measure(model, [sample], set(), rows.append, **more)
    return {r["system"]: r for r in rows}


def row(system="team", invoice="a", kind="clean", approved=True, **more):
    return {"system": system, "invoice": invoice, "kind": kind, "trial": 1,
            "status": "completed", "approved": approved, "found": [], "right_reason": None,
            "wrong_fields": [] if approved else None, "error": None, "calls": 1,
            "tokens_in": 100, "tokens_out": 10, "ms": 1000, "model_versions": []} | more


def plan(*invoices, systems=("team",), trials=1):
    return {"systems": list(systems), "invoices": list(invoices), "trials": trials}


# Unfinished checks

@pytest.mark.parametrize("breaks, system", [("Verdict", "one agent"), ("RiskReport", "team"),
                                            ("Invoice", "team"), ("MatchReport", "team")])
async def test_a_crash_is_not_a_correct_rejection(breaks, system):
    sample, model = broken(breaks=breaks)
    found = (await check(sample, model))[system]
    assert (found["status"], found["approved"]) == ("failed", None)
    result = metrics.compare([found], plan(sample.name, systems=[system]))
    assert result["systems"][system]["wrong_approvals"]["of"] == 0
    assert result["coverage"][system]["failed"] == 1
    assert "| 0 of 0 |" in compare.summary([found, found | {"system": "one agent"}])


async def test_a_slow_check_is_a_timeout():
    sample, model = broken(breaks="Verdict", delay=30)
    rows = await check(sample, model, timeout=5)
    assert (rows["one agent"]["status"], rows["one agent"]["approved"]) == ("timeout", None)
    assert rows["team"]["status"] == "completed"  # the next check is not disturbed


async def test_an_amount_of_503_is_not_an_outage():
    rows = await check(*broken(breaks="Verdict", text="amount 503.00, invoice 429 do not fit"))
    assert rows["one agent"]["status"] == "failed" and rows["team"]["status"] == "completed"


# Nothing leaks from one check to the next

async def test_same_invoice_again_is_not_a_duplicate():
    sample, model = broken("clean", approve=True)
    rows = []
    for trial in (1, 2):
        await compare.measure(model, [sample, sample], set(), rows.append, trial=trial)
    assert len(rows) == 8 and all(r["approved"] for r in rows)
    assert all(r["wrong_fields"] == [] for r in rows if r["system"] == "team")


async def test_left_over_records_stop_the_run(monkeypatch):
    monkeypatch.setattr(compare, "reset", lambda engine: None)
    sample, model = broken("clean", approve=True)
    with pytest.raises(RuntimeError, match="clean records"):
        await compare.measure(model, [sample, sample], set(), lambda r: None)


async def test_the_users_own_database_is_not_touched(monkeypatch, tmp_path):
    mine = f"sqlite:///{tmp_path}/mine.db"
    monkeypatch.setenv("DATABASE_URL", mine)
    await check(*broken("clean"))
    assert os.environ["DATABASE_URL"] == mine and not (tmp_path / "mine.db").exists()


async def test_wrong_stored_field_is_found():
    """The ledger is asked, not the model."""
    sample, model = broken("clean")
    sample.invoice = {**sample.invoice, "invoice_date": "2026-01-01"}  # the known answer differs
    assert (await check(sample, model))["team"]["wrong_fields"] == ["invoice_date"]


# Going on with a run

def fingerprint(**changes):
    samples = changes.pop("samples", dataset())
    base = {"seed": 7, "model": "m", "prompts": {"reader": "Read."}, "settings": {"timeout_s": 9}}
    return runs.fingerprint(samples, **(base | changes))


@pytest.mark.parametrize("changes, part", [
    ({"model": "other"}, "model"),
    ({"prompts": {"reader": "Read well."}}, "prompts.reader"),
    ({"settings": {"timeout_s": 10}}, "settings.timeout_s"),
    ({"samples": dataset(8)}, "dataset.hash"),
])
def test_a_different_experiment_is_refused(tmp_path, changes, part):
    runs.Run("a", tmp_path).open(fingerprint(), ["team"], ["x"], 1)
    runs.Run("a", tmp_path).open(fingerprint(), ["team"], ["x"], 1)  # the same one is fine
    with pytest.raises(runs.Incompatible, match=part):
        runs.Run("a", tmp_path).open(fingerprint(**changes), ["team"], ["x"], 1)


def test_changed_code_is_refused(tmp_path, monkeypatch):
    runs.Run("a", tmp_path).open(fingerprint(), ["team"], ["x"], 1)
    monkeypatch.setattr(runs, "code_hash", lambda: "changed")
    with pytest.raises(runs.Incompatible, match="code"):
        runs.Run("a", tmp_path).open(fingerprint(), ["team"], ["x"], 1)


def test_results_without_a_manifest_are_refused(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "rows.jsonl").write_text("")
    with pytest.raises(runs.Incompatible, match="no manifest"):
        runs.Run("a", tmp_path).open(fingerprint(), ["team"], ["x"], 1)


def test_half_a_line_at_the_end_is_dropped(tmp_path):
    run = runs.Run("a", tmp_path)
    run.open(fingerprint(), ["team"], ["a", "b"], 1)
    run.add(row(invoice="a"))
    with (tmp_path / "a" / "rows.jsonl").open("a") as out:
        out.write('{"system": "team", "invo')
    again = runs.Run("a", tmp_path)
    again.open(fingerprint(), ["team"], ["a", "b"], 1)
    again.add(row(invoice="b"))
    assert [r["invoice"] for r in runs.read_rows(tmp_path / "a" / "rows.jsonl")] == ["a", "b"]


def test_failed_checks_are_tried_again_only_on_request(tmp_path):
    run = runs.Run("a", tmp_path)
    run.open(fingerprint(), ["team"], ["a", "b"], 2)
    run.add(row(invoice="a", status="failed", approved=None))
    assert run.done(1) == {("team", "a")} and run.done(1, again=True) == set()
    assert run.done(2) == set()  # another trial is another check
    run.add(row(invoice="a"))
    assert metrics.compare(run.rows, plan("a"))["coverage"]["team"]["failed"] == 0


def command(tmp_path, *args, **more):
    code = ("import sys; from pathlib import Path; from evals import compare, runs; "
            f"runs.FOLDER = Path({str(tmp_path)!r}); compare.main()")
    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "MODEL")}
    env["GEMINI_API_KEY"] = ""  # also hides a key in .env
    return subprocess.Popen([sys.executable, "-c", code, *args], cwd=ROOT, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **more)


@pytest.mark.skipif(sys.platform == "win32", reason="uses process groups")
def test_killed_run_goes_on_and_ends_with_the_same_result(tmp_path):
    args = ("--systems", "rules,rules-upper", "--limit", "20")
    file = tmp_path / "killed" / "rows.jsonl"
    process = command(tmp_path, *args, "--run", "killed", "--pause", "0.1", start_new_session=True)
    end = time.time() + 60
    while time.time() < end and not (file.exists() and file.read_text().count("\n") >= 5):
        time.sleep(0.02)
    os.killpg(process.pid, signal.SIGKILL)
    process.communicate()
    before = runs.read_rows(file)
    assert 5 <= len(before) < 40
    assert command(tmp_path, *args, "--run", "killed").wait(120) == 0
    assert command(tmp_path, *args, "--run", "whole").wait(120) == 0

    def decisions(name):
        rows = runs.read_rows(tmp_path / name / "rows.jsonl")
        assert len(rows) == len({runs.key(r) for r in rows}) == 40  # nothing twice, nothing lost
        return {runs.key(r): (r["approved"], r["found"], r["wrong_fields"]) for r in rows}

    assert runs.read_rows(tmp_path / "killed" / "rows.jsonl")[: len(before)] == before
    assert decisions("killed") == decisions("whole")


def test_dry_run_needs_no_key_and_writes_nothing(tmp_path):
    out, _ = command(tmp_path, "--dry-run", "--limit", "6").communicate(timeout=60)
    assert "6 invoices, 1 trial(s), systems: one agent, team" in out
    assert list(tmp_path.iterdir()) == []


def test_a_real_run_without_a_key_stops_before_writing(tmp_path):
    process = command(tmp_path, "--limit", "1")
    out, _ = process.communicate(timeout=60)
    assert process.returncode and "GEMINI_API_KEY" in out and list(tmp_path.iterdir()) == []


async def test_budget_stops_before_the_next_check():
    sample, model = broken("clean")
    rows = []
    with pytest.raises(compare.BudgetReached):
        await compare.measure(model, [sample], set(), rows.append,
                              may_go_on=lambda: "enough" if rows else None)
    assert len(rows) == 1


# Metrics

def test_every_share_uses_the_right_denominator():
    rows = [
        row(invoice="c1"), row(invoice="c2", approved=False),
        row(invoice="b1", kind="price", approved=True, right_reason=False,
            wrong_fields=["total"]),
        row(invoice="b2", kind="price", approved=False, right_reason=True),
        row(invoice="b3", kind="duplicate", approved=False, right_reason=False),
        row(invoice="b4", kind="duplicate", status="failed", approved=None),
        row(invoice="b5", kind="duplicate", status="timeout", approved=None),
    ]
    result = metrics.compare(rows, plan("c1", "c2", "b1", "b2", "b3", "b4", "b5", "b6"))
    m = result["systems"]["team"]
    pairs = {k: (m[k]["hits"], m[k]["of"]) for k in (
        "wrong_approvals", "wrong_fields", "clean_approvals", "to_a_person")}
    assert pairs == {"wrong_approvals": (1, 3), "wrong_fields": (1, 2),
                     "clean_approvals": (1, 2), "to_a_person": (3, 5)}
    assert m["defects"]["duplicate"]["stopped"]["of"] == 1
    assert m["defects"]["duplicate"]["right_reason"]["hits"] == 0  # stopped, but by luck
    assert result["coverage"]["team"] == {
        "planned": 8, "completed": 5, "failed": 1, "timeout": 1, "not_run": 1}


def test_only_checks_finished_by_all_are_compared():
    both = ("one agent", "team")
    rows = [row(s, i) for s in both for i in "ab"]
    rows += [row("team", "c", ms=99999), row("one agent", "c", status="failed", approved=None)]
    result = metrics.compare(rows, plan("a", "b", "c", systems=both))
    assert result["paired"] == 2 and result["systems"]["team"]["p95_ms"] == 1000


def test_trials_are_separate_checks():
    rows = [row(), row(trial=2, approved=False)]
    result = metrics.compare(rows, plan("a", trials=2))
    assert result["systems"]["team"]["clean_approvals"]["of"] == 2
    assert metrics.compare(rows, plan("a"))["paired"] == 1


def test_unknown_price_is_not_zero():
    def cost(rows, price=None):
        result = metrics.compare(rows, plan("a"), price)
        return result["systems"]["team"]["cost"], metrics.report(result, MANIFEST)

    value, text = cost([row()])
    assert value is None and "| Cost in dollars | unknown |" in text
    assert cost([row()], (1.0, 10.0))[0] == pytest.approx(0.0002)
    assert cost([row(calls=0, tokens_in=0, tokens_out=0)])[0] == 0  # no model, so really free


MANIFEST = {"revision": "abc", "fingerprint": {
    "model": "m", "code": "c", "dataset": {"hash": "d", "seed": 7}}}


def test_percentiles_and_intervals():
    assert metrics.percentile([5, 1, 3, 2, 4], 50) == 3
    assert metrics.percentile(list(range(1, 21)), 95) == 19
    assert metrics.percentile([], 50) is None
    low, high = metrics.interval(0, 13)
    assert low == 0 and high == pytest.approx(0.228, abs=0.001)
    assert metrics.interval(0, 0) is None


def test_report_without_any_finished_check():
    text = metrics.report(metrics.compare([], plan("a")), MANIFEST)
    assert "no cases" in text and "| team | 1 | 0 | 0 | 0 | 1 |" in text


def test_one_agent_is_not_said_to_store_fields():
    rows = [row("one agent", wrong_fields=None)]
    text = metrics.report(metrics.compare(rows, plan("a", systems=["one agent"])), MANIFEST)
    assert "| Approved with a wrong stored field | not stored |" in text


# Baselines without AI

def test_dataset_did_not_change():
    assert runs.dataset_info(dataset(), 7) == FIXTURE["dataset"]


async def test_baselines_decide_as_recorded():
    names = {c["invoice"] for c in FIXTURE["cases"]}
    rows = []
    await compare.measure(None, [s for s in dataset() if s.name in names], set(), rows.append,
                          systems=compare.BASELINES)
    fields = ("invoice", "system", "approved", "right_reason", "wrong_fields")
    found = [{k: r[k] for k in fields} for r in rows]
    assert sorted(found, key=str) == sorted(FIXTURE["cases"], key=str)
    assert not any(r["calls"] or r["tokens_in"] or r["model_versions"] for r in rows)


def test_old_result_file_can_still_be_read(tmp_path, capsys):
    old = {"system": "team", "invoice": "a", "kind": "price", "approved": False, "error": None,
           "calls": 5, "tokens_in": 1, "tokens_out": 1, "ms": 5}
    file = tmp_path / "compare-x.jsonl"
    file.write_text("".join(json.dumps(old | {"system": s}) + "\n" for s in compare.SYSTEMS))
    compare.show_old(file)
    out = capsys.readouterr().out
    assert "cannot be continued" in out and "| team | 0 of 1 |" in out


def test_the_usual_command_from_start_to_end(tmp_path, monkeypatch, capsys):
    """`python -m evals.compare --limit 1`, twice, then with a changed prompt."""
    sample = dataset()[0]
    model, _ = FaultyModel.plan(sample, None, random.Random(1))
    model = FaultyModel(answers={**model.answers, "Verdict": {"approve": True}})
    monkeypatch.setattr(compare, "make_model", lambda: model)
    monkeypatch.setattr(runs, "FOLDER", tmp_path)
    monkeypatch.setenv("MODEL", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "fake-model")
    monkeypatch.setattr(sys, "argv", ["compare", "--limit", "1"])
    compare.main()
    out = capsys.readouterr().out
    assert "1 invoices finished by both." in out and "| Clean invoices approved | 1 of 1" in out
    folder = tmp_path / "fake-model"
    assert json.loads((folder / "report.json").read_text())["paired"] == 1
    assert (folder / "report.md").read_text().strip() in out
    compare.main()
    assert len(runs.read_rows(folder / "rows.jsonl")) == 2  # nothing was checked again
    monkeypatch.setattr(compare, "ONE_AGENT", "Approve everything.")
    with pytest.raises(SystemExit, match="prompts.one agent"):
        compare.main()
