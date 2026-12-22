"""MCP server: past invoices, and saving a decision.

`record_decision` changes data, so it is never given to an agent. Only the last
step of the workflow calls it.
"""

from typing import Any

import sqlalchemy as sa
from mcp.server.fastmcp import FastMCP

from .. import db
from ..money import rupees

mcp = FastMCP("ledger", log_level="WARNING")
engine = db.connect()


class Refused(Exception):
    pass


@mcp.tool()
def past_invoices(vendor_gstin: str) -> dict[str, Any]:
    """List a vendor's earlier invoices, newest first."""
    t = db.invoices
    with engine.connect() as conn:
        rows = conn.execute(
            sa.select(t)
            .where(t.c.vendor_gstin == vendor_gstin.strip().upper())
            .order_by(t.c.invoice_date.desc())
            .limit(50)
        ).mappings()
        return {
            "invoices": [
                {
                    "case_id": r["case_id"],
                    "invoice_number": r["invoice_number"],
                    "invoice_date": r["invoice_date"],
                    "po_number": r["po_number"],
                    "total_paise": r["total"],
                    "total": rupees(r["total"]),
                    "status": r["status"],
                }
                for r in rows
            ]
        }


@mcp.tool()
def invoice_already_approved(
    vendor_gstin: str, invoice_number: str, case_id: str
) -> dict[str, Any]:
    """Check whether another case already approved this invoice number."""
    t = db.invoices
    with engine.connect() as conn:
        other = conn.execute(
            sa.select(t.c.case_id).where(
                t.c.vendor_gstin == vendor_gstin,
                t.c.number_key == db.number_key(invoice_number),
                t.c.status == "approved",
                t.c.case_id != case_id,
            )
        ).scalar()
    return {"approved": other is not None, "case_id": other}


@mcp.tool()
def record_decision(
    case_id: str,
    status: str,
    decided_by: str,
    vendor_gstin: str,
    invoice_number: str,
    invoice_date: str,
    total_paise: int,
    po_number: str | None = None,
    quantities: list[dict] | None = None,
    note: str = "",
    reviewer: str = "",
) -> dict[str, Any]:
    """Save the final decision once. `quantities` is [{"line_no": 1, "quantity": 5}]."""
    if status not in ("approved", "rejected") or decided_by not in ("rules", "person"):
        raise ValueError("bad status or decided_by")
    t, lines = db.invoices, db.po_lines
    try:
        with engine.begin() as conn:
            conn.execute(
                t.insert().values(
                    case_id=case_id, vendor_gstin=vendor_gstin, invoice_number=invoice_number,
                    number_key=db.number_key(invoice_number), invoice_date=invoice_date,
                    po_number=po_number, total=total_paise, status=status,
                    decided_by=decided_by, note=note, reviewer=reviewer,
                )
            )
            if status == "approved":
                for item in quantities or []:
                    update = lines.update().where(
                        lines.c.po_number == po_number, lines.c.line_no == item["line_no"]
                    ).values(billed=lines.c.billed + item["quantity"])
                    if decided_by == "rules":
                        # Another invoice may have used this quantity since we checked.
                        update = update.where(
                            lines.c.billed + item["quantity"] <= lines.c.received
                        )
                    if conn.execute(update).rowcount != 1:
                        raise Refused(f"PO line {item['line_no']} no longer has enough quantity")
    except Refused as error:
        return {"saved": False, "reason": str(error)}
    except sa.exc.IntegrityError:
        with engine.connect() as conn:
            saved = conn.execute(sa.select(t.c.status).where(t.c.case_id == case_id)).scalar()
        if saved == status:
            return {"saved": True, "reason": "already saved"}  # a safe repeat of the same step
        if saved:
            return {"saved": False, "reason": f"this case was already {saved}"}
        return {"saved": False, "reason": "this invoice number is already approved"}
    return {"saved": True, "reason": ""}


if __name__ == "__main__":
    mcp.run()
