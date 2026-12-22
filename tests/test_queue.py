"""A real Celery worker and a real Redis. Runs only when TEST_REDIS_URL is set."""

import os
import signal
import subprocess
import sys
import time

import pytest
import redis

from ledgercrew import cases
from ledgercrew.storage import open_checkpointer

from .test_workflow import billed, sample

URL = os.getenv("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_REDIS_URL is not set")


@pytest.fixture
async def start_worker(records, monkeypatch):
    redis.Redis.from_url(URL).flushdb()
    async with open_checkpointer(setup=True):
        pass
    monkeypatch.setenv("REDIS_URL", URL)
    monkeypatch.setenv("LEASE_SECONDS", "3")
    started = []

    def start(delay="0"):
        worker = subprocess.Popen(
            [sys.executable, "-m", "celery", "-A", "ledgercrew.worker", "worker", "-c", "2",
             "--loglevel", "WARNING"],
            env={**os.environ, "SCRIPTED_DELAY": delay}, start_new_session=True,
        )
        started.append(worker)
        return worker

    yield start
    for worker in started:
        if worker.poll() is None:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()


def wait(check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("waited too long")


def send(engine, name):
    from ledgercrew.worker import app, run_case

    app.conf.broker_url = URL
    case_id = cases.create(engine, name, sample(name))
    run_case.delay(case_id)
    return case_id


def test_worker_finishes_cases(records, start_worker):
    start_worker()
    ids = [send(records, n) for n in ("01_clean", "02_no_po_number", "04_bank_changed")]
    wait(lambda: all(cases.get(records, i)["status"] in ("done", "waiting") for i in ids))
    assert [cases.get(records, i)["status"] for i in ids] == ["done", "done", "waiting"]


def test_killed_worker_loses_nothing(records, start_worker):
    first = start_worker(delay="0.7")
    case_id = send(records, "01_clean")
    wait(lambda: (cases.get(records, case_id)["view"] or {}).get("invoice"))
    os.killpg(first.pid, signal.SIGKILL)
    first.wait()
    assert cases.get(records, case_id)["status"] == "running"
    time.sleep(3.5)  # the lease runs out
    start_worker()
    wait(lambda: cases.get(records, case_id)["status"] == "done")
    view = cases.get(records, case_id)["view"]
    assert [s["who"] for s in view["steps"]].count("reader") == 1
    assert billed(records, "PO-1001", 1) == 40  # billed once, not twice
