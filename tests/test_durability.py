"""Nothing is lost, repeated or secretly changed when parts of the system fail."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from ledgercrew import cases, db, graph, history, outbox, work, worker
from ledgercrew.api import app
from ledgercrew.storage import open_checkpointer

from .test_cases import answer
from .test_workflow import billed, sample


@pytest.fixture
async def engine(records):
    async with open_checkpointer(setup=True):
        pass
    return records


def happened(engine, case_id):
    return [e["what"] for e in history.read(engine, case_id)["entries"]]


# Outbox

def test_message_is_saved_with_the_case(records):
    case_id = cases.create(records, "x", "text")
    sent = []
    assert outbox.send(records, sent.append) == 1 and sent == [case_id]
    assert outbox.send(records, sent.append) == 0  # not sent again


def test_message_stays_when_the_queue_is_down(records):
    first, second = (cases.create(records, "x", "text") for _ in range(2))

    def down(case_id):
        raise ConnectionError

    with pytest.raises(ConnectionError):
        outbox.send(records, down)
    assert outbox.waiting(records)["count"] == 2
    sent = []
    outbox.send(records, sent.append)
    assert sent == [first, second]


def test_nothing_is_sent_for_a_change_that_failed(records, monkeypatch):
    def broken(*args, **detail):
        raise RuntimeError

    monkeypatch.setattr(history, "add", broken)
    with pytest.raises(RuntimeError):
        cases.create(records, "x", "text")
    assert outbox.waiting(records)["count"] == 0 and cases.recent(records) == []


def test_two_senders_together_send_everything(records):
    ids = {cases.create(records, "x", "text") for _ in range(12)}
    sent, ready = [], threading.Barrier(3)

    def sender(_):
        ready.wait()
        outbox.send(records, sent.append)

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(sender, range(3)))
    assert set(sent) == ids and outbox.waiting(records)["count"] == 0
    if records.dialect.name == "postgresql":
        assert len(sent) == 12  # SQLite may send twice, which the lease makes harmless


def test_lost_message_is_replaced_once(records, monkeypatch):
    case_id = cases.create(records, "x", "text")
    outbox.send(records, lambda _: None)  # the queue loses it
    assert outbox.rescue(records) == 0  # it may still be on its way
    monkeypatch.setattr(outbox, "STUCK_AFTER", -1)
    assert outbox.rescue(records) == 1
    monkeypatch.setattr(outbox, "STUCK_AFTER", 60)
    assert outbox.rescue(records) == 0
    sent = []
    outbox.send(records, sent.append)
    assert sent == [case_id]


def test_queue_that_comes_back_gets_the_message(records, monkeypatch):
    monkeypatch.setenv("DEMO", "1")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:1/0")
    works, sent = [], []

    def publish(args, **options):
        if not works:
            raise ConnectionError("down")
        sent.append(args[0])

    monkeypatch.setattr(worker.run_case, "apply_async", publish)
    with TestClient(app) as client:
        reply = client.post("/api/samples/01_clean")
        assert reply.status_code == 202  # the visitor is not bothered with it
        time.sleep(0.5)
        queue = client.get("/api/system").json()["queue"]
        assert queue["error"] == "ConnectionError" and queue["waiting"]["count"] == 1
        works.append(True)
        end = time.time() + 8
        while time.time() < end and not sent:
            time.sleep(0.05)
        assert sent == [reply.json()["case_id"]]


@pytest.mark.skipif(not shutil.which("redis-server"), reason="needs redis-server")
def test_real_redis_that_starts_after_the_invoice(records, monkeypatch, tmp_path):
    with socket.socket() as free:
        free.bind(("localhost", 0))
        port = free.getsockname()[1]
    url = f"redis://localhost:{port}/0"
    monkeypatch.setenv("DEMO", "1")
    monkeypatch.setenv("REDIS_URL", url)
    monkeypatch.setattr(worker.app.conf, "broker_url", url)
    started = []
    try:
        with TestClient(app) as client:
            case_id = client.post("/api/samples/01_clean").json()["case_id"]
            time.sleep(1)
            assert client.get(f"/api/cases/{case_id}").json()["status"] == "queued"
            started.append(subprocess.Popen(
                ["redis-server", "--port", str(port), "--save", "", "--dir", str(tmp_path)],
                stdout=subprocess.DEVNULL, start_new_session=True))
            started.append(subprocess.Popen(
                [sys.executable, "-m", "celery", "-A", "ledgercrew.worker", "worker", "-c", "1",
                 "--loglevel", "ERROR"], env=dict(os.environ), start_new_session=True))
            end = time.time() + 40
            while time.time() < end:
                case = client.get(f"/api/cases/{case_id}").json()
                if case["status"] == "done":
                    break
                time.sleep(0.2)
            assert case["view"]["outcome"]["status"] == "approved"
    finally:
        for process in reversed(started):
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        worker.app.close()  # forget the connections to this Redis
        worker.app.amqp._producer_pool = None


# A case that kills its workers

def test_crashing_case_is_given_up_and_explained(records, monkeypatch):
    monkeypatch.setenv("LEASE_SECONDS", "-1")
    monkeypatch.setenv("MAX_ATTEMPTS", "3")
    case_id = cases.create(records, "x", "text")
    assert sum(cases.claim(records, case_id) is not None for _ in range(20)) == 3
    case = cases.get(records, case_id)
    assert case["status"] == "failed" and "started 3 times" in case["error"]
    assert cases.unfinished(records) == []
    assert happened(records, case_id) == ["added", "started", "started", "started", "given up"]
    # A worker cannot bring it back, a person can.
    assert not cases.retry(records, case_id, who="worker")
    assert cases.retry(records, case_id, who="Asha")
    assert cases.claim(records, case_id)


def test_success_gives_all_tries_back(records):
    case_id = cases.create(records, "x", "text")
    for _ in range(12):  # many questions and answers are not many crashes
        token = cases.claim(records, case_id)
        assert token and cases.finish(records, case_id, token, "waiting")
        cases.answer(records, case_id, {"question": "q", "action": "approve", "note": "ok"})


# History

async def test_history_tells_the_whole_story(engine):
    case_id = cases.create(engine, "x", sample("05_price_raised"), who="Ravi")
    await work.process(engine, case_id)
    answer(engine, case_id, note="new price agreed")
    await work.process(engine, case_id)
    found = history.read(engine, case_id)
    assert found["broken_at"] is None
    assert [(e["who"], e["what"]) for e in found["entries"]] == [
        ("Ravi", "added"), ("worker", "started"), ("rules", "asked a person"),
        ("Asha", "answered"), ("worker", "started"), ("person", "approved")]
    assert found["entries"][2]["detail"] == {"problems": ["price"]}
    assert found["entries"][3]["detail"]["note"] == "new price agreed"


@pytest.mark.parametrize("change, place", [
    (lambda t: t.update().where(t.c.number == 2).values(who="someone else"), 2),
    (lambda t: t.update().where(t.c.number == 1).values(detail={"name": "other"}), 1),
    (lambda t: t.delete().where(t.c.number == 2), 2),
    (lambda t: t.delete().where(t.c.number == 3), 3),  # the end of the chain
])
def test_changed_history_is_noticed(records, change, place):
    case_id = cases.create(records, "x", "text")
    cases.finish(records, case_id, cases.claim(records, case_id), "failed", "e")
    assert history.read(records, case_id)["broken_at"] is None
    with records.begin() as conn:
        conn.execute(change(db.case_events))
    assert history.read(records, case_id)["broken_at"] == place


def test_history_cannot_be_forged_without_the_key(records, monkeypatch):
    monkeypatch.setenv("HISTORY_KEY", "secret")
    case_id = cases.create(records, "x", "text")
    assert history.read(records, case_id)["broken_at"] is None
    monkeypatch.setenv("HISTORY_KEY", "guess")
    assert history.read(records, case_id)["broken_at"] == 1


def test_entries_made_together_keep_their_order(records):
    """Ten people answer at once. One wins, and the chain is still whole."""
    case_id = cases.create(records, "x", "text")
    cases.finish(records, case_id, cases.claim(records, case_id), "waiting")
    ready = threading.Barrier(10)

    def click(n):
        ready.wait()
        return cases.answer(records, case_id, {"question": "q", "action": "approve",
                                               "reviewer": f"person {n}"})

    with ThreadPoolExecutor(10) as pool:
        assert sum(pool.map(click, range(10))) == 1
    assert history.read(records, case_id)["broken_at"] is None
    assert happened(records, case_id).count("answered") == 1


# New versions

async def test_open_case_starts_again_with_a_new_workflow(engine, monkeypatch):
    """The person is asked again: an answer to the old check does not decide the new one."""
    case_id = cases.create(engine, "x", sample("05_price_raised"))
    await work.process(engine, case_id)
    old = cases.get(engine, case_id)["view"]["question"]
    monkeypatch.setattr(graph, "WORKFLOW", 2)
    answer(engine, case_id)
    await work.process(engine, case_id)
    case = cases.get(engine, case_id)
    assert (case["status"], case["workflow"]) == ("waiting", 2)
    assert case["view"]["question"] != old and billed(engine, "PO-1001", 1) == 0
    assert "started again with a new workflow" in happened(engine, case_id)
    answer(engine, case_id)
    await work.process(engine, case_id)
    assert cases.get(engine, case_id)["status"] == "done"
    assert billed(engine, "PO-1001", 1) == 20


async def test_old_database_is_upgraded_with_its_data(engine):
    new = ("attempts", "workflow", "seal")
    with engine.begin() as conn:
        for table in ("outbox", "case_events"):
            conn.execute(sa.text(f"DROP TABLE {table}"))
        for column in new:
            conn.execute(sa.text(f"ALTER TABLE cases DROP COLUMN {column}"))
        old_code = sa.text("INSERT INTO cases (case_id, name, document, status, created, view, "
                           "lease_until) VALUES (:id, 'x', :text, 'queued', 1, '{}', 0)")
        conn.execute(old_code, {"id": "before", "text": sample("01_clean")})
    for _ in range(2):  # a second start changes nothing
        db.create_tables(engine)
    with engine.begin() as conn:  # an old process that still runs can go on writing
        conn.execute(old_code, {"id": "during", "text": sample("02_no_po_number")})
    for case_id in ("before", "during"):
        await work.process(engine, case_id)
        assert cases.get(engine, case_id)["status"] == "done"
        assert history.read(engine, case_id)["broken_at"] is None


# System page

async def test_system_numbers(engine, monkeypatch):
    monkeypatch.setenv("DEMO", "1")
    with TestClient(app) as client:
        for name in ("01_clean", "05_price_raised"):
            case_id = client.post(f"/api/samples/{name}").json()["case_id"]
            end = time.time() + 20
            while time.time() < end and client.get(
                    f"/api/cases/{case_id}").json()["status"] not in ("done", "waiting"):
                time.sleep(0.1)
        question = client.get(f"/api/cases/{case_id}").json()["view"]["question"]
        client.post(f"/api/cases/{case_id}/answer",
                    json={"question": question, "action": "reject", "note": "too expensive"})
        end = time.time() + 20
        while time.time() < end and client.get(f"/api/cases/{case_id}").json()["status"] != "done":
            time.sleep(0.1)
        numbers = client.get("/api/system").json()
        story = client.get(f"/api/cases/{case_id}/history").json()
    assert numbers["status"] == {"queued": 0, "running": 0, "waiting": 0, "done": 2, "failed": 0}
    # Two checks. The work after the answer is not a third one.
    assert numbers["check_ms"]["count"] == 2 and numbers["check_ms"]["p50"] > 0
    assert numbers["agents"]["matcher"]["count"] == 2
    assert numbers["queue"] == {"kind": "inside the website process", "error": None,
                                "waiting": {"count": 0, "oldest_s": 0}}
    assert story["intact"] and story["entries"][0]["who"] == "Demo reviewer"
    assert "seal" not in story["entries"][0]
