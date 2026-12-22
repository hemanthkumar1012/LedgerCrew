"""The background queue. Start it with: celery -A ledgercrew.worker worker"""

import asyncio

from celery import Celery
from celery.signals import worker_ready

from . import cases, config, db, outbox
from .work import Busy, process

app = Celery("ledgercrew", broker=config.redis_url() or "redis://localhost:6379/0")
app.conf.update(
    task_ignore_result=True,
    # Remove a message only after the work is done, so a killed worker does not lose it.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 600},
    broker_connection_retry_on_startup=True,
)


@app.task(bind=True, max_retries=None)
def run_case(self, case_id: str, failures: int = 0) -> None:
    engine = db.connect()
    try:
        asyncio.run(process(engine, case_id))
    except Busy:
        raise self.retry(countdown=config.lease_seconds() / 3) from None
    except Exception:
        # The case is marked failed. Try twice more, then leave it for a person. The tries are
        # also counted in the database, because a killed worker forgets `failures`.
        if failures >= 2 or not cases.retry(engine, case_id, who="worker"):
            raise
        run_case.apply_async((case_id, failures + 1), countdown=5 * 2**failures)
    finally:
        engine.dispose()


@worker_ready.connect
def pick_up_lost_cases(**_) -> None:
    engine = db.connect()
    for case_id in cases.unfinished(engine):
        run_case.delay(case_id)
    outbox.send(engine, run_case.delay)
    engine.dispose()
