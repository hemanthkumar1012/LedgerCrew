"""MCP server: purchase orders and goods received (read only)."""

from typing import Any

import sqlalchemy as sa
from mcp.server.fastmcp import FastMCP

from .. import db
from ..money import rupees

mcp = FastMCP("procurement", log_level="WARNING")
engine = db.connect()


def load_order(conn, po_number: str) -> dict | None:
    orders, lines = db.purchase_orders, db.po_lines
    query = sa.select(orders).where(orders.c.po_number == po_number)
    order = conn.execute(query).mappings().first()
    if order is None:
        return None
    rows = conn.execute(
        sa.select(lines).where(lines.c.po_number == po_number).order_by(lines.c.line_no)
    ).mappings()
    return {
        **order,
        "lines": [
            {
                "line_no": r["line_no"],
                "description": r["description"],
                "ordered": r["ordered"],
                "received": r["received"],
                "already_billed": r["billed"],
                "unit_price_paise": r["unit_price"],
                "unit_price": rupees(r["unit_price"]),
                "gst_rate": r["gst_rate"],
            }
            for r in rows
        ],
    }


@mcp.tool()
def get_purchase_order(po_number: str) -> dict[str, Any]:
    """Get one purchase order with its lines, quantities received and quantities already billed."""
    with engine.connect() as conn:
        order = load_order(conn, po_number.strip().upper())
    return {"found": order is not None, "order": order}


@mcp.tool()
def find_orders_for_vendor(vendor_gstin: str) -> dict[str, Any]:
    """List a vendor's purchase orders. Use it when an invoice has no PO number or a wrong one."""
    orders = db.purchase_orders
    with engine.connect() as conn:
        numbers = conn.execute(
            sa.select(orders.c.po_number)
            .where(orders.c.vendor_gstin == vendor_gstin.strip().upper())
            .order_by(orders.c.order_date.desc())
            .limit(20)
        ).scalars()
        return {"orders": [load_order(conn, n) for n in numbers]}


if __name__ == "__main__":
    mcp.run()
