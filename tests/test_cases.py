"""Leases, crashes and answers, with the real worker code."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from ledgercrew import cases, work
from ledgercrew.storage import open_checkpointer

from .test_workflow import sample, status


@pytest.fixture
async def engine(records):
    async with open_checkpointer(setup=True):
        pass
    return records


def answer(engine, case_id, action="approve", note="ok", **extra):
    question = cases.get(engine, case_id)["view"]["question"]
    return cases.answer(engine, case_id, {"question": question, "action": action, "note": note,
                                          "fields": {}, "reviewer": "Asha", **extra})


def test_only_one_worker_gets_a_case(records):
    case_id = cases.create(records, "x", "text")
    ready = threading.Barrier(8)

    def claim(_):
        ready.wait()
        return cases.claim(records, case_id)

    with ThreadPoolExecutor(8) as pool:
        tokens = [t for t in pool.map(claim, range(8)) if t]
    assert len(tokens) == 1


def test_case_of_a_dead_worker_becomes_free(records, monkeypatch):
    monkeypatch.setenv("LEASE_SECONDS", "-1")
    case_id = cases.create(records, "x", "text")
    old = cases.claim(records, case_id)
    assert cases.unfinished(records) == [case_id]
    new = cases.claim(records, case_id)
    assert new and new != old
    # The old worker wakes up late. It must not change anything.
    assert not cases.renew(records, case_id, old)
    assert not cases.finish(records, case_id, old, "done")


async def test_clean_invoice(engine):
    case_id = cases.create(engine, "x", sample("01_clean"))
    await work.process(engine, case_id)
    case = cases.get(engine, case_id)
    assert case["status"] == "done"
    assert case["view"]["outcome"]["status"] == "approved"


async def test_answer_continues_the_case(engine):
    case_id = cases.create(engine, "x", sample("05_price_raised"))
    await work.process(engine, case_id)
    assert cases.get(engine, case_id)["status"] == "waiting"
    assert answer(engine, case_id)
    assert not answer(engine, case_id, action="reject")  # the second click is too late
    await work.process(engine, case_id)
    assert cases.get(engine, case_id)["status"] == "done"
    assert status(engine, case_id) == "approved"


async def test_old_answer_is_not_used_for_a_new_question(engine):
    """'Approve' is refused for a duplicate, which leads to a second question."""
    first = cases.create(engine, "x", sample("01_clean"))
    await work.process(engine, first)
    case_id = cases.create(engine, "x", sample("01_clean"))
    await work.process(engine, case_id)
    before = cases.get(engine, case_id)["view"]["question"]
    answer(engine, case_id)
    await work.process(engine, case_id)
    case = cases.get(engine, case_id)
    assert case["status"] == "waiting" and case["view"]["question"] != before
    assert "already approved" in case["view"]["refused"]
    # The same job runs again, as after a crash. The old answer is still stored.
    cases._change(engine, cases.t.c.case_id == case_id, status="queued")
    await work.process(engine, case_id)
    assert cases.get(engine, case_id)["status"] == "waiting"


async def test_stopped_worker_is_continued_by_another(engine, monkeypatch):
    case_id = cases.create(engine, "x", sample("01_clean"))
    seen, show = [], cases.show

    def die_after_matching(engine, case_id, token, view):
        show(engine, case_id, token, view)
        if view.get("match") and not seen:
            seen.append(True)
            raise KeyboardInterrupt

    monkeypatch.setenv("LEASE_SECONDS", "0.5")
    monkeypatch.setattr(cases, "show", die_after_matching)
    with pytest.raises(BaseException):  # noqa: B017
        await work.advance(engine, case_id, cases.claim(engine, case_id))
    monkeypatch.setattr(cases, "show", show)
    await asyncio.sleep(0.6)
    await work.process(engine, case_id)
    case = cases.get(engine, case_id)
    assert case["status"] == "done"
    assert case["view"]["outcome"] == {"status": "approved", "decided_by": "rules"}
    readers = [s for s in case["view"]["steps"] if s["who"] == "reader"]
    assert len(readers) == 1, case["view"]["steps"]  # it went on, it did not start again


async def test_second_worker_is_told_the_case_is_busy(engine):
    case_id = cases.create(engine, "x", sample("01_clean"))
    cases.claim(engine, case_id)
    with pytest.raises(work.Busy):
        await work.process(engine, case_id)


async def test_worker_stops_when_it_loses_the_case(engine, monkeypatch):
    monkeypatch.setenv("LEASE_SECONDS", "0.3")
    monkeypatch.setenv("SCRIPTED_DELAY", "0.5")
    case_id = cases.create(engine, "x", sample("01_clean"))
    job = asyncio.create_task(work.process(engine, case_id))
    await asyncio.sleep(0.05)
    while cases.get(engine, case_id)["status"] != "running":
        await asyncio.sleep(0.02)
    cases._change(engine, cases.t.c.case_id == case_id, worker="someone-else")
    await asyncio.wait_for(job, 10)
    case = cases.get(engine, case_id)
    assert case["worker"] == "someone-else" and case["status"] == "running"
    assert status(engine, case_id) is None


async def test_broken_model_setup_marks_the_case_failed(engine, monkeypatch):
    case_id = cases.create(engine, "x", sample("01_clean"))
    monkeypatch.setenv("MODEL", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        await work.process(engine, case_id)
    case = cases.get(engine, case_id)
    assert case["status"] == "failed" and "GEMINI_API_KEY" in case["error"]
    monkeypatch.setenv("MODEL", "scripted")
    assert cases.retry(engine, case_id)
    await work.process(engine, case_id)
    assert cases.get(engine, case_id)["status"] == "done"
