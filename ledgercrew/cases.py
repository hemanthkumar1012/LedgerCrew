"""The list of cases, and the rules for who may work on one.

    queued -> running -> done
                      -> waiting -> (a person answers) -> queued
                      -> failed  -> (try again)        -> queued

A worker holds a case with a lease. It renews the lease while it lives, so a case held by a
crashed worker becomes free again after a short time. A case that keeps crashing its workers is
given up and shown as failed.

Each change, its history entry and its queue message are saved in one transaction.
"""

import time
import uuid

import sqlalchemy as sa

from . import config, db, history
from .graph import WORKFLOW

t = db.cases


def create(engine, name: str, document: str, who: str = "system", *,
           pdf: bytes | None = None) -> str:
    case_id = uuid.uuid4().hex[:12]
    with engine.begin() as conn:
        conn.execute(t.insert().values(
            case_id=case_id, name=name, document=document, status="queued",
            created=time.time(), view={}, workflow=WORKFLOW,
        ))
        if pdf is not None:
            conn.execute(db.pdfs.insert().values(case_id=case_id, content=pdf))
        history.add(conn, case_id, who, "added", name=name)
        _message(conn, case_id)
    return case_id


def _message(conn, case_id: str) -> None:
    from . import outbox  # outbox needs this module

    outbox.add(conn, case_id)


def created_last_hour(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            sa.select(sa.func.count()).where(t.c.created > time.time() - 3600)
        ).scalar_one()


def get(engine, case_id: str) -> dict | None:
    with engine.connect() as conn:
        has_pdf = sa.exists().where(db.pdfs.c.case_id == t.c.case_id)
        query = sa.select(t, has_pdf.label("has_pdf")).where(t.c.case_id == case_id)
        row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def recent(engine, limit: int = 100) -> list[dict]:
    query = sa.select(t.c.case_id, t.c.name, t.c.label, t.c.status, t.c.created, t.c.view)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            query.order_by(t.c.created.desc()).limit(limit)).mappings()]


def _change(engine, *where, **values) -> bool:
    with engine.begin() as conn:
        return conn.execute(t.update().where(*where).values(**values)).rowcount == 1


def claim(engine, case_id: str) -> str | None:
    """Take the case. Returns a worker token, or None if there is nothing to do or it is taken."""
    token, now = uuid.uuid4().hex, time.time()
    free = sa.and_(t.c.case_id == case_id, sa.or_(
        t.c.status == "queued", sa.and_(t.c.status == "running", t.c.lease_until < now)))
    with engine.begin() as conn:
        # This first change also locks the row, so the numbers read below cannot change.
        taken = conn.execute(t.update().where(free).values(
            status="running", worker=token, lease_until=now + config.lease_seconds(), error=None,
            attempts=t.c.attempts + 1)).rowcount == 1
        if not taken:
            return None
        attempt = conn.execute(sa.select(t.c.attempts).where(t.c.case_id == case_id)).scalar_one()
        if attempt > config.max_attempts():
            error = (f"The check was started {attempt - 1} times and never finished. "
                     "Look at the worker's log before you try again.")
            conn.execute(t.update().where(t.c.case_id == case_id).values(
                status="failed", worker=None, error=error))
            history.add(conn, case_id, "system", "given up", tries=attempt - 1)
            return None
        history.add(conn, case_id, "worker", "started", attempt=attempt)
    return token


def renew(engine, case_id: str, token: str) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.worker == token, t.c.status == "running",
                   lease_until=time.time() + config.lease_seconds())


def show(engine, case_id: str, token: str, view: dict) -> bool:
    return _change(engine, t.c.case_id == case_id, t.c.worker == token, view=view)


def finish(engine, case_id: str, token: str, status: str, error: str | None = None) -> bool:
    success = {} if status == "failed" else {"attempts": 0}
    with engine.begin() as conn:
        done = conn.execute(t.update().where(t.c.case_id == case_id, t.c.worker == token).values(
            status=status, worker=None, error=error, **success)).rowcount == 1
        if done:
            view = conn.execute(sa.select(t.c.view).where(t.c.case_id == case_id)).scalar_one()
            if status == "waiting":
                codes = sorted({f["code"] for f in view.get("findings") or []})
                history.add(conn, case_id, "rules", "asked a person", problems=codes)
            elif status == "done":
                outcome = view.get("outcome") or {}
                history.add(conn, case_id, outcome.get("decided_by", "rules"),
                            outcome.get("status", "finished"))
            else:
                history.add(conn, case_id, "worker", "stopped", error=error)
    return done


def answer(engine, case_id: str, answer: dict) -> bool:
    """Only the first answer counts when two people click at the same moment."""
    with engine.begin() as conn:
        ok = conn.execute(t.update().where(t.c.case_id == case_id, t.c.status == "waiting").values(
            status="queued", answer=answer)).rowcount == 1
        if ok:
            history.add(conn, case_id, answer.get("reviewer") or "person", "answered",
                        **{k: answer[k] for k in ("action", "note", "fields") if answer.get(k)})
            _message(conn, case_id)
    return ok


def retry(engine, case_id: str, who: str = "person") -> bool:
    """A person starts again with all tries. A worker only uses up the ones that are left."""
    where = [t.c.case_id == case_id, t.c.status == "failed"]
    values = {"status": "queued"}
    if who == "worker":
        where.append(t.c.attempts < config.max_attempts())
    else:
        values["attempts"] = 0
    with engine.begin() as conn:
        ok = conn.execute(t.update().where(*where).values(**values)).rowcount == 1
        if ok:
            history.add(conn, case_id, who, "tried again")
            if who != "worker":  # a worker sends its own message, with a pause
                _message(conn, case_id)
    return ok


def new_workflow(engine, case_id: str, token: str, version: int) -> None:
    """The saved steps belong to another version of the workflow, so the check starts again."""
    with engine.begin() as conn:
        if conn.execute(t.update().where(t.c.case_id == case_id, t.c.worker == token).values(
                workflow=version, answer=None)).rowcount == 1:
            history.add(conn, case_id, "system", "started again with a new workflow",
                        version=version)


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
