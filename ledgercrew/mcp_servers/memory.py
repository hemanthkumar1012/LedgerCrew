"""MCP server: what people decided about a vendor before, and why.

Only reasons typed by a reviewer are stored, never text from an invoice alone. So a supplier
cannot write into this memory.
"""

import time
from typing import Any

import sqlalchemy as sa
from mcp.server.fastmcp import FastMCP

from .. import db
from ..embeddings import cosine, make_embedder

mcp = FastMCP("memory", log_level="WARNING")
engine = db.connect()
embedder = make_embedder()


@mcp.tool()
def recall_notes(vendor_gstin: str, about: str) -> dict[str, Any]:
    """Find up to 3 earlier reviewer decisions about this vendor that are closest to a topic."""
    t = db.vendor_notes
    mine = (t.c.vendor_gstin == vendor_gstin.strip().upper(), t.c.embedder == embedder.name)
    with engine.connect() as conn:
        if conn.execute(sa.select(t.c.case_id).where(*mine).limit(1)).first() is None:
            return {"notes": []}  # no need to pay for an embedding
        wanted = embedder.query(about)
        columns = sa.select(t.c.case_id, t.c.text, t.c.created)
        if engine.dialect.name == "postgresql":
            query = columns.where(*mine).order_by(t.c.embedding.cosine_distance(wanted)).limit(3)
            rows = [dict(r) for r in conn.execute(query).mappings()]
        else:
            every = conn.execute(columns.add_columns(t.c.embedding).where(*mine)).mappings()
            ranked = sorted(every, key=lambda r: cosine(r["embedding"], wanted), reverse=True)
            rows = [{k: r[k] for k in ("case_id", "text", "created")} for r in ranked[:3]]
    return {"notes": rows}


@mcp.tool()
def save_note(case_id: str, vendor_gstin: str, text: str) -> dict[str, Any]:
    """Store a reviewer's reason. Saving the same case again changes nothing."""
    values = {
        "case_id": case_id, "vendor_gstin": vendor_gstin, "text": text, "created": time.time(),
        "embedder": embedder.name, "embedding": embedder.document(text),
    }
    try:
        with engine.begin() as conn:
            conn.execute(db.vendor_notes.insert().values(**values))
    except sa.exc.IntegrityError:
        return {"saved": False}
    return {"saved": True}


if __name__ == "__main__":
    mcp.run()
