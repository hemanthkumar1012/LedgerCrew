import random

import pytest

from evals import compare
from evals.compare import QuotaReached, measure, summary
from evals.faults import FAULTS, FaultyModel
from evals.invoices import dataset, make
from evals.stress import run
from ledgercrew import checks
from ledgercrew.seed import reset
from ledgercrew.tools import Toolbox


def test_generated_invoices_are_readable():
    """The known answer passes our own check, so the generator does not cheat."""
    for sample in dataset():
        assert checks.check_reading(sample.invoice, sample.text) == [], sample.name


def test_dataset_is_always_the_same():
    assert [s.text for s in dataset()] == [s.text for s in dataset()]
    assert len(dataset()) == 60


def test_a_fault_changes_only_the_answer():
    sample = make("clean", random.Random(3), 500)
    for fault in FAULTS:
        text, invoice = sample.text, str(sample.invoice)
        FaultyModel.plan(sample, fault, random.Random(1))
        assert (sample.text, str(sample.invoice)) == (text, invoice)


async def test_no_wrong_payment_in_a_small_stress_run(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")  # restored after the test
    monkeypatch.setenv("MODEL", "scripted")
    table = await run(120, first_seed=9000)
    for row in table.values():
        assert not row.get("wrong payment") and not row.get("wrong booking")
    assert table["no mistake"]["right payment"]


class Answers(FaultyModel):
    """Perfect team answers, and one agent that approves everything."""

    def _generate(self, *args, **kwargs):
        if self.fail:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return super()._generate(*args, **kwargs)

    fail: bool = False


async def test_comparison_counts_and_continues(monkeypatch):
    monkeypatch.setattr(compare, "WAITS", ())
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("MODEL", "scripted")
    rng = random.Random(5)
    rows = []
    for kind in ("clean", "bank_changed"):
        sample = make(kind, rng, 600)
        model, _ = FaultyModel.plan(sample, None, rng)
        model = Answers(answers={**model.answers, "Verdict": {"approve": True}})
        with pytest.raises(QuotaReached):  # a used-up quota is not a result
            await measure(Answers(answers={}, fail=True), [sample], set(), rows.append)
        await measure(model, [sample], set(), rows.append)
        done = {(r["system"], r["invoice"]) for r in rows}
        await measure(model, [sample], done, rows.append)  # nothing left to do
    assert len(rows) == 4
    text = summary(rows)
    assert "| one agent | 1 of 1 | 1 of 1 |" in text
    assert "| team | 0 of 1 | 1 of 1 | 3.0 |" in text


async def test_every_invoice_gets_the_expected_result(records, runner):
    """With perfect agents, all 24 clean invoices pass and all 36 bad ones are explained."""
    async with Toolbox() as toolbox:
        for sample in dataset():
            reset(records)
            model, _ = FaultyModel.plan(sample, None, random.Random(1))
            result = await runner(toolbox, model).check(sample.text)
            if sample.must_find is None:
                assert result["outcome"]["status"] == "approved", sample.name
            else:
                found = {f["code"] for f in result["__interrupt__"][0].value["findings"]}
                assert sample.must_find in found, sample.name


async def test_busy_model_is_tried_again(monkeypatch):
    monkeypatch.setattr(compare, "WAITS", (0, 0))
    tries = []

    async def system(*args):
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("503 UNAVAILABLE")
        return True, {}

    assert await compare.patiently(system, None, None, None) == (True, {})
