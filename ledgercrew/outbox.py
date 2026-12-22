"""Sends saved messages to the queue.

A message is marked as sent after it was handed over. If the process dies in between, it is sent
twice, which is harmless: only one worker can take a case.
"""

import time

import sqlalchemy as sa

from . import cases, db

t = db.outbox
STUCK_AFTER = 60  # seconds


def add(conn, case_id: str) -> None:
    conn.execute(t.insert().values(case_id=case_id, created=time.time()))


def send(engine, publish, limit: int = 50) -> int:
    """Hand over waiting messages, oldest first. Stops at the first error, which it raises."""
    sent = 0
    while sent < limit:
        with engine.begin() as conn:
            # Another process may be sending too. It then takes the next message, not this one.
            row = conn.execute(
                sa.select(t.c.id, t.c.case_id).where(t.c.sent.is_(None)).order_by(t.c.id).limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if row is None:
                break
            publish(row.case_id)
            conn.execute(t.update().where(t.c.id == row.id).values(sent=time.time()))
        sent += 1
    return sent


def rescue(engine) -> int:
    """New messages for cases whose old message got lost, for example when Redis was emptied."""
    now, found = time.time(), 0
    for case_id in cases.unfinished(engine):
        with engine.begin() as conn:
            newest = conn.execute(
                sa.select(sa.func.max(sa.case((t.c.sent.is_(None), now), else_=t.c.sent)))
                .where(t.c.case_id == case_id)).scalar()
            if newest is None or now - newest > STUCK_AFTER:
                add(conn, case_id)
                found += 1
    return found


def clean(engine, older_than: float = 7 * 86400) -> None:
    with engine.begin() as conn:
        conn.execute(t.delete().where(t.c.sent < time.time() - older_than))


def waiting(engine) -> dict:
    with engine.connect() as conn:
        count, oldest = conn.execute(
            sa.select(sa.func.count(), sa.func.min(t.c.created)).where(t.c.sent.is_(None))).one()
    return {"count": count, "oldest_s": round(time.time() - oldest, 1) if oldest else 0}
