"""Whole cases through the real graph and real MCP servers. Only the model is scripted."""

import json
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

from ledgercrew import db
from ledgercrew.graph import to_run
from ledgercrew.offline import ScriptedModel
from ledgercrew.tools import Toolbox

SAMPLES = Path(__file__).parent.parent / "samples"
EXPECTED = json.loads((SAMPLES / "expected.json").read_text())


def sample(name):
    return (SAMPLES / f"{name}.txt").read_text(encoding="utf-8")


def found_codes(result):
    return {f["code"] for f in result["__interrupt__"][0].value["findings"]}


def billed(engine, po, line_no):
    t = db.po_lines
    with engine.connect() as conn:
        return conn.execute(sa.select(t.c.billed).where(
            t.c.po_number == po, t.c.line_no == line_no)).scalar()


def status(engine, case_id):
    t = db.invoices
    with engine.connect() as conn:
        return conn.execute(sa.select(t.c.status).where(t.c.case_id == case_id)).scalar()


@pytest.mark.parametrize("name", EXPECTED)
async def test_samples(name, records, runner):
    async with Toolbox() as toolbox:
        result = await runner(toolbox).check(sample(name))
    if EXPECTED[name]["needs_person"]:
        assert found_codes(result) == {EXPECTED[name]["must_find"]}
        assert status(records, "case-1") is None
    else:
        assert result["outcome"] == {"status": "approved", "decided_by": "rules"}
        assert status(records, "case-1") == "approved"


async def test_agents_never_get_the_writing_tool(records):
    async with Toolbox() as toolbox:
        names = {t.name for a in ("matcher", "risk") for t in toolbox.for_agent(a)}
    assert "record_decision" not in names


async def test_same_invoice_sent_twice(records, runner):
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        await run.check(sample("01_clean"), "first")
        result = await run.check(sample("01_clean"), "second")
        assert "duplicate" in found_codes(result)
        # Even a person cannot approve the same number twice.
        result = await run.answer("second", action="approve", note="")
        assert "already approved" in result["__interrupt__"][0].value["refused"]
        result = await run.answer("second", action="reject", note="duplicate")
    assert result["outcome"]["status"] == "rejected"
    assert billed(records, "PO-1001", 1) == 40


async def test_person_can_approve_with_a_reason(records, runner):
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        await run.check(sample("05_price_raised"))
        result = await run.answer(action="approve", note="new price agreed")
    assert result["outcome"] == {"status": "approved", "decided_by": "person"}
    assert billed(records, "PO-1001", 1) == 20


async def test_unknown_answer_is_not_an_approval(records, runner):
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        await run.check(sample("05_price_raised"))
        result = await run.answer(action="ok")
    assert result["__interrupt__"][0].value["refused"]
    assert status(records, "case-1") is None


async def test_person_corrects_the_order_number(records, runner):
    wrong = sample("01_clean").replace("PO-1001", "PO-1004")
    async with Toolbox() as toolbox:
        run = runner(toolbox)
        result = await run.check(wrong)
        assert found_codes(result) == {"no_order"}
        result = await run.answer(action="correct", fields={"po_number": "PO-1001"})
        # The invoice still shows the wrong number, so it stays with the person.
        assert found_codes(result) == {"order_differs"}
        result = await run.answer(action="approve", note="typing mistake")
    assert result["outcome"]["status"] == "approved"
    assert billed(records, "PO-1001", 1) == 40


async def test_quantity_used_up_between_check_and_save(records):
    """Two invoices pass the check together, but only one fits."""
    async with Toolbox() as toolbox:
        def save(case_id):
            return toolbox.call(
                "record_decision", case_id=case_id, status="approved", decided_by="rules",
                vendor_gstin="X", invoice_number=case_id, invoice_date="2026-12-01",
                total_paise=1, po_number="PO-1004", quantities=[{"line_no": 1, "quantity": 5}])
        assert (await save("a"))["saved"]
        assert not (await save("b"))["saved"]
        assert (await save("a"))["saved"]  # repeating a finished save changes nothing
    assert billed(records, "PO-1004", 1) == 5
    assert status(records, "b") is None


class Broken(ScriptedModel):
    """Fails for one kind of answer."""

    breaks: str

    def _generate(self, *args, **kwargs):
        if self.breaks in self.tool_names:
            raise TimeoutError("model is down")
        return super()._generate(*args, **kwargs)


@pytest.mark.parametrize("breaks, agent", [
    ("Invoice", "reader"), ("MatchReport", "matcher"), ("RiskReport", "risk"),
])
async def test_failed_agent_means_a_person_decides(breaks, agent, records, runner):
    async with Toolbox() as toolbox:
        result = await runner(toolbox, Broken(breaks=breaks)).check(sample("01_clean"))
    assert found_codes(result) == {"agent_failed"}
    message = result["__interrupt__"][0].value["findings"][0]["message"]
    assert f"The {agent} agent" in message and "model is down" in message
    assert result["runs"][agent] == 2  # it was tried again first


class Unsure(ScriptedModel):
    """The matcher is unsure until it is asked a second time."""

    second_look: bool = True
    ask: bool = True

    def match(self, asked, data):
        calls = super().match(asked, data)
        if calls[0][0] == "MatchReport":
            calls[0][1]["sure"] = self.second_look and "Compare the wording" in asked
        return calls

    def plan(self, asked, data):
        questions = [{"agent": "matcher", "question": "Compare the wording of line 1."}]
        return [("Plan", {"questions": questions if self.ask else [], "reason": "no question"})]


async def test_matcher_and_risk_run_at_the_same_time(records, runner, monkeypatch):
    monkeypatch.setenv("SCRIPTED_DELAY", "0.3")
    async with Toolbox() as toolbox:
        result = await runner(toolbox).check(sample("01_clean"))
    steps = {s["who"]: s for s in result["steps"]}
    alone = steps["matcher"]["ms"] + steps["risk"]["ms"]
    ends = [datetime.fromisoformat(steps[n]["at"]) for n in ("reader", "rules")]
    assert steps["matcher"]["calls"] == steps["risk"]["calls"] == 2
    assert (ends[1] - ends[0]).total_seconds() * 1000 < alone * 0.8
    assert result["runs"] == {"reader": 1, "matcher": 1, "risk": 1}


async def test_a_good_question_settles_the_doubt(records, runner):
    async with Toolbox() as toolbox:
        result = await runner(toolbox, Unsure()).check(sample("01_clean"))
    assert result["outcome"]["status"] == "approved"
    assert result["runs"] == {"reader": 1, "matcher": 2, "risk": 1}  # risk is not disturbed
    assert any("Compare the wording" in s["text"] for s in result["steps"])


@pytest.mark.parametrize("model, runs", [
    (Unsure(second_look=False), 2),  # asked once more, then never again
    (Unsure(ask=False), 1),
])
async def test_agent_that_stays_unsure_means_a_person_decides(model, runs, records, runner):
    async with Toolbox() as toolbox:
        result = await runner(toolbox, model).check(sample("01_clean"))
    assert found_codes(result) == {"unsure"}
    assert result["runs"]["matcher"] == runs


async def test_broken_planner_does_not_stop_the_case(records, runner):
    class BrokenPlan(Unsure):
        def plan(self, asked, data):
            raise TimeoutError

    async with Toolbox() as toolbox:
        result = await runner(toolbox, BrokenPlan()).check(sample("01_clean"))
    assert found_codes(result) == {"unsure"}


async def test_one_agent_fails_while_the_other_works(records, runner):
    """Both write their results at the same time, and neither gets lost."""
    async with Toolbox() as toolbox:
        result = await runner(toolbox, Broken(breaks="RiskReport")).check(sample("05_price_raised"))
    assert found_codes(result) == {"agent_failed", "price"}


def test_only_agents_without_a_report_run():
    assert to_run({}) == ["reader"]
    assert to_run({"invoice": {}}) == ["matcher", "risk"]
    assert to_run({"invoice": {}, "match": {"sure": True}}) == ["risk"]
    assert to_run({"invoice": {}, "match": {}, "runs": {"risk": 2}}) == []
    assert to_run({"runs": {"reader": 2}}) == []
