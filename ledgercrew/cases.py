"""The list of cases, and the rules for who may work on one.

    queued -> running -> done
                      -> waiting -> (a person answers) -> queued
                      -> failed  -> (try again)        -> queued

A worker holds a case with a lease. It renews the lease while it lives, so a case held by a
crashed worker becomes free again after a short time.
"""

import time
import uuid

import sqlalchemy as sa

from . import config, db

t = db.cases


def create(engine, name: str, document: str) -> str:
    case_id = uuid.uuid4().hex[:12]
    with engine.begin() as conn:
        conn.execute(t.insert().values(
            case_id=case_id, name=name, document=document, status="queued",
            created=time.time(), view={},
        ))
    return case_id


def created_last_hour(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            sa.select(sa.func.count()).where(t.c.created > time.time() - 3600)
        ).scalar_one()


def get(engine, case_id: str) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(sa.select(t).where(t.c.case_id == case_id)).mappings().first()
    return dict(row) if row else None


def recent(engine, limit: int = 100) -> list[dict]:
    query = sa.select(t.c.case_id, t.c.name, t.c.status, t.c.created, t.c.view)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            query.order_by(t.c.created.desc()).limit(limit)).mappings()]


def _change(engine, *where, **values) -> bool:
    with engine.begin() as conn:
        return conn.execute(t.update().where(*where).values(**values)).rowcount == 1


def claim(engine, case_id: str) -> str | None:
    """Take the case. Returns a worker token, or None if someone else has it."""
    token, now = uuid.uuid4().hex, time.time()
    free = sa.or_(
        t.c.status == "queued", sa.and_(t.c.status == "running", t.c.lease_until < now)
    )
    ok = _change(engine, t.c.case_id == case_id, free, status="running", worker=token,
                 lease_until=now + config.lease_seconds(), error=None)
    return token if ok else None


def renew(engine, case_id: str, token: str) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.worker == token, t.c.status == "running",
                   lease_until=time.time() + config.lease_seconds())


def show(engine, case_id: str, token: str, view: dict) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.worker == token, view=view)


def finish(engine, case_id: str, token: str, status: str, error: str | None = None) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.worker == token,
                   status=status, worker=None, error=error)


def answer(engine, case_id: str, answer: dict) -> bool:
    """Only the first answer counts when two people click at the same moment."""
    return _change(engine, t.c.case_id == case_id, t.c.status == "waiting",
                   status="queued", answer=answer)


def retry(engine, case_id: str) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.status == "failed", status="queued")


def working(engine) -> bool:
    with engine.connect() as conn:
        query = sa.select(t.c.case_id).where(t.c.status.in_(("queued", "running"))).limit(1)
        return conn.execute(query).first() is not None


def unfinished(engine) -> list[str]:
    """Cases that should be moving but may have lost their queue message."""
    lost = sa.or_(
        t.c.status == "queued",
        sa.and_(t.c.status == "running", t.c.lease_until < time.time()),
    )
    with engine.connect() as conn:
        return list(conn.execute(sa.select(t.c.case_id).where(lost)).scalars())
