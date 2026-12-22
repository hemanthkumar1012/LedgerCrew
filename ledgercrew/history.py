"""What happened to each case, who did it, and whether the record was changed later.

Every entry is sealed together with the seal of the entry before. Changing, removing or reordering
an old entry breaks the chain. Set HISTORY_KEY to a secret: without it, the seals still catch
mistakes, but someone with access to the database could compute new ones.
"""

import hashlib
import hmac
import json
import time

import sqlalchemy as sa

from . import config, db

t = db.case_events


def _seal(before: str, entry: dict) -> str:
    fields = {k: entry[k] for k in ("case_id", "number", "at", "who", "what", "detail")}
    text = before + json.dumps(fields, sort_keys=True, ensure_ascii=False)
    return hmac.new(config.history_key(), text.encode(), hashlib.sha256).hexdigest()


def add(conn, case_id: str, who: str, what: str, **detail) -> None:
    """Call this in the transaction that changes the case, after the change.

    The change locks the row of the case, so two entries cannot get the same number.
    """
    number = conn.execute(
        sa.select(sa.func.coalesce(sa.func.max(t.c.number), 0) + 1).where(t.c.case_id == case_id)
    ).scalar_one()
    before = conn.execute(
        sa.select(db.cases.c.seal).where(db.cases.c.case_id == case_id)
    ).scalar_one()
    entry = {"case_id": case_id, "number": number, "at": round(time.time(), 3), "who": who,
             "what": what, "detail": detail}
    entry["seal"] = _seal(before, entry)
    conn.execute(t.insert().values(**entry))
    conn.execute(db.cases.update().where(db.cases.c.case_id == case_id)
                 .values(seal=entry["seal"]))


def read(engine, case_id: str) -> dict:
    """The entries, and the number of the first one that does not fit (None if all do)."""
    with engine.connect() as conn:
        rows = conn.execute(
            sa.select(t).where(t.c.case_id == case_id).order_by(t.c.number)).mappings()
        entries = [dict(r) for r in rows]
        last = conn.execute(
            sa.select(db.cases.c.seal).where(db.cases.c.case_id == case_id)).scalar()
    broken, before = None, ""
    for place, entry in enumerate(entries, 1):
        if entry["number"] != place or entry["seal"] != _seal(before, entry):
            broken = place
            break
        before = entry["seal"]
    if broken is None and before != (last or ""):
        broken = len(entries) + 1  # entries at the end are missing
    return {"entries": entries, "broken_at": broken}
