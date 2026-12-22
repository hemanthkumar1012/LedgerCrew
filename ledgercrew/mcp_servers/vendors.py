"""MCP server: the approved vendor list (read only)."""

from typing import Any

import sqlalchemy as sa
from mcp.server.fastmcp import FastMCP

from .. import db

mcp = FastMCP("vendors", log_level="WARNING")
engine = db.connect()


@mcp.tool()
def get_vendor(gstin: str) -> dict[str, Any]:
    """Get an approved vendor by GSTIN, including the bank account we have on file."""
    with engine.connect() as conn:
        row = conn.execute(
            sa.select(db.vendors).where(db.vendors.c.gstin == gstin.strip().upper())
        ).mappings().first()
    return {"found": row is not None, "vendor": dict(row) if row else None}


@mcp.tool()
def search_vendors(name: str) -> dict[str, Any]:
    """Find approved vendors whose name contains this text."""
    query = (
        sa.select(db.vendors.c.gstin, db.vendors.c.name, db.vendors.c.active)
        .where(db.vendors.c.name.icontains(name.strip(), autoescape=True))
        .limit(10)
    )
    with engine.connect() as conn:
        return {"vendors": [dict(r) for r in conn.execute(query).mappings()]}


if __name__ == "__main__":
    mcp.run()
