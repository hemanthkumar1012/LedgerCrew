"""Numbers for the system page. All of them come from the database, nothing is estimated."""

import math
import time
from collections import Counter

import sqlalchemy as sa

from . import config, db
from .graph import WORKFLOW

DAY = 86400


def overview(engine) -> dict:
    c, e = db.cases, db.case_events
    since = time.time() - DAY
    with engine.connect() as conn:
        status = dict(conn.execute(
            sa.select(c.c.status, sa.func.count()).group_by(c.c.status)).all())
        events = conn.execute(
            sa.select(e.c.case_id, e.c.at, e.c.what).where(e.c.at > since)
            .order_by(e.c.case_id, e.c.number)).all()
        views = conn.execute(sa.select(c.c.view).where(c.c.created > since)).scalars().all()
    agents = {}
    for view in views:
        for step in view.get("steps") or []:
            if step["who"] in ("reader", "matcher", "risk") and "ms" in step:
                agents.setdefault(step["who"], []).append(step)
    return {
        "status": {s: status.get(s, 0) for s in ("queued", "running", "waiting", "done", "failed")},
        "last_day": dict(Counter(what for _, _, what in events)),
        "check_ms": spread(check_times(events)),
        "agents": {
            name: spread([s["ms"] for s in steps]) | {
                "failed": sum(s["text"].startswith("failed") for s in steps),
                "tokens": sum(s["tokens_in"] + s["tokens_out"] for s in steps)}
            for name, steps in sorted(agents.items())},
        "database": engine.dialect.name,
        "workflow": WORKFLOW,
        "max_attempts": config.max_attempts(),
        "history_has_key": config.history_key() != b"no secret set",
    }


def check_times(events) -> list[float]:
    """From a worker's start until the case waits for a person or is finished.

    The short work after a person answered is not a check, so it is left out.
    """
    times, started, before = [], {}, {}
    for case_id, at, what in events:
        if what == "started" and before.get(case_id) != "answered":
            started[case_id] = at
        elif case_id in started and what in ("asked a person", "approved", "rejected"):
            times.append((at - started.pop(case_id)) * 1000)
        before[case_id] = what
    return times


def spread(values: list[float]) -> dict:
    if not values:
        return {"count": 0, "p50": None, "p95": None}
    values = sorted(values)
    p50, p95 = (round(values[math.ceil(p * len(values)) - 1]) for p in (0.5, 0.95))
    return {"count": len(values), "p50": p50, "p95": p95}
