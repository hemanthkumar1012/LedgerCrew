"""Sample company records. Every company, GSTIN and bank account here is made up."""

from . import db
from .gst import check_character


def gstin(first_14: str) -> str:
    return first_14 + check_character(first_14)


BUYER = gstin("37AAACL0001A1Z")  # Andhra Pradesh
STATIONERY = gstin("37AABCS1111B1Z")  # same state as the buyer
COMPUTERS = gstin("29AABCD2222C1Z")  # Karnataka
CLEANING = gstin("37AABCK3333D1Z")

VENDORS = [
    dict(gstin=STATIONERY, name="Sample Seshachalam Stationery", bank_account="000011112222",
         ifsc="TEST0000001", active=True),
    dict(gstin=COMPUTERS, name="Sample Deccan Computers", bank_account="000033334444",
         ifsc="TEST0000002", active=True),
    dict(gstin=CLEANING, name="Sample Kapila Cleaning", bank_account="000055556666",
         ifsc="TEST0000003", active=True),
]

ORDERS = [
    dict(po_number="PO-1001", vendor_gstin=STATIONERY, order_date="2026-11-02"),
    dict(po_number="PO-1002", vendor_gstin=COMPUTERS, order_date="2026-11-10"),
    dict(po_number="PO-1003", vendor_gstin=CLEANING, order_date="2026-11-12"),
    dict(po_number="PO-1004", vendor_gstin=STATIONERY, order_date="2026-11-20"),
]


def line(po, no, description, ordered, received, price, rate, billed=0):
    return dict(po_number=po, line_no=no, description=description, ordered=ordered,
                received=received, billed=billed, unit_price=price * 100, gst_rate=rate)


LINES = [
    line("PO-1001", 1, "A4 copier paper, 75 GSM, ream", 100, 100, 250, 18),
    line("PO-1001", 2, "Blue ball pen, box of 20", 30, 30, 160, 18),
    line("PO-1002", 1, "Wireless keyboard and mouse set", 25, 25, 1400, 18),
    line("PO-1002", 2, "24 inch monitor", 10, 6, 9000, 18),
    line("PO-1003", 1, "Floor cleaner, 5 litre can", 40, 40, 450, 18, billed=20),
    line("PO-1004", 1, "Whiteboard, 4 x 3 feet", 8, 8, 1900, 18),
]

PAST_INVOICES = [
    dict(case_id="old-1", vendor_gstin=CLEANING, invoice_number="KC/26/101",
         number_key="KC26101", invoice_date="2026-11-25", po_number="PO-1003",
         total=1062000, status="approved", decided_by="person", note=""),
]


def seed(url: str | None = None) -> None:
    engine = db.connect(url)
    db.metadata.drop_all(engine)
    db.create_tables(engine)
    fill(engine)
    engine.dispose()


def reset(engine) -> None:
    """Back to the sample data, without touching the tables themselves."""
    with engine.begin() as conn:
        for table in reversed(db.metadata.sorted_tables):
            conn.execute(table.delete())
    fill(engine)


def fill(engine) -> None:
    with engine.begin() as conn:
        conn.execute(db.vendors.insert(), VENDORS)
        conn.execute(db.purchase_orders.insert(), ORDERS)
        conn.execute(db.po_lines.insert(), LINES)
        conn.execute(db.invoices.insert(), PAST_INVOICES)
