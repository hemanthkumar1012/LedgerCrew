"""Company records: vendors, purchase orders, goods received and past invoices."""

import re
from pathlib import Path

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from . import config

metadata = sa.MetaData()
EMBEDDING_SIZE = 768

vendors = sa.Table(
    "vendors",
    metadata,
    sa.Column("gstin", sa.String(15), primary_key=True),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("bank_account", sa.String, nullable=False),
    sa.Column("ifsc", sa.String, nullable=False),
    sa.Column("active", sa.Boolean, nullable=False, default=True),
)

purchase_orders = sa.Table(
    "purchase_orders",
    metadata,
    sa.Column("po_number", sa.String, primary_key=True),
    sa.Column("vendor_gstin", sa.ForeignKey("vendors.gstin"), nullable=False),
    sa.Column("order_date", sa.String, nullable=False),
)

po_lines = sa.Table(
    "po_lines",
    metadata,
    sa.Column("po_number", sa.ForeignKey("purchase_orders.po_number"), primary_key=True),
    sa.Column("line_no", sa.Integer, primary_key=True),
    sa.Column("description", sa.String, nullable=False),
    sa.Column("ordered", sa.Integer, nullable=False),
    sa.Column("received", sa.Integer, nullable=False, default=0),
    sa.Column("billed", sa.Integer, nullable=False, default=0),
    sa.Column("unit_price", sa.BigInteger, nullable=False),  # paise
    sa.Column("gst_rate", sa.Float, nullable=False),
)

invoices = sa.Table(
    "invoices",
    metadata,
    sa.Column("case_id", sa.String, primary_key=True),
    sa.Column("vendor_gstin", sa.String, nullable=False),
    sa.Column("invoice_number", sa.String, nullable=False),
    sa.Column("number_key", sa.String, nullable=False),
    sa.Column("invoice_date", sa.String, nullable=False),
    sa.Column("po_number", sa.String),
    sa.Column("total", sa.BigInteger, nullable=False),  # paise
    sa.Column("status", sa.String, nullable=False),  # approved or rejected
    sa.Column("decided_by", sa.String, nullable=False),
    sa.Column("reviewer", sa.String, nullable=False, default=""),
    sa.Column("note", sa.String, nullable=False, default=""),
)

# What people decided about a vendor before, and why.
vendor_notes = sa.Table(
    "vendor_notes",
    metadata,
    sa.Column("case_id", sa.String, primary_key=True),
    sa.Column("vendor_gstin", sa.String, nullable=False, index=True),
    sa.Column("text", sa.String, nullable=False),
    sa.Column("created", sa.Float, nullable=False),
    # Vectors from two different embedders cannot be compared, so we store which one made it.
    sa.Column("embedder", sa.String, nullable=False),
    sa.Column("embedding", Vector(EMBEDDING_SIZE).with_variant(sa.JSON, "sqlite"), nullable=False),
)

# One row per uploaded invoice. `view` is what the website shows.
cases = sa.Table(
    "cases",
    metadata,
    sa.Column("case_id", sa.String, primary_key=True),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("label", sa.String(80)),
    sa.Column("document", sa.String, nullable=False),
    sa.Column("status", sa.String, nullable=False, index=True),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("view", sa.JSON, nullable=False),
    sa.Column("answer", sa.JSON),
    sa.Column("worker", sa.String),
    sa.Column("lease_until", sa.Float, nullable=False, default=0),
    sa.Column("error", sa.String),
    # Times a worker took the case since the last success. A crash cannot reset it.
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    # Version of the workflow that the saved steps belong to.
    sa.Column("workflow", sa.Integer, nullable=False, server_default="1"),
    # Seal of the last history entry, so that removing entries at the end is noticed.
    sa.Column("seal", sa.String, nullable=False, server_default=""),
)

# Keep binary payloads out of case polling, workflow state and audit entries.
pdfs = sa.Table(
    "invoice_pdfs",
    metadata,
    sa.Column("case_id", sa.ForeignKey("cases.case_id", ondelete="CASCADE"), primary_key=True),
    sa.Column("content", sa.LargeBinary, nullable=False),
)

# Messages for the queue. They are written together with the change that needs them, and sent
# afterwards. So a change is never saved without its message, even when the queue is down.
outbox = sa.Table(
    "outbox",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("case_id", sa.String, nullable=False, index=True),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("sent", sa.Float),
)
sa.Index("outbox_unsent", outbox.c.id, sqlite_where=outbox.c.sent.is_(None),
         postgresql_where=outbox.c.sent.is_(None))

# Everything that happened to a case. Entries are only added. See history.py.
case_events = sa.Table(
    "case_events",
    metadata,
    sa.Column("case_id", sa.String, primary_key=True),
    sa.Column("number", sa.Integer, primary_key=True),
    sa.Column("at", sa.Float, nullable=False),
    sa.Column("who", sa.String, nullable=False),
    sa.Column("what", sa.String, nullable=False),
    sa.Column("detail", sa.JSON, nullable=False),
    sa.Column("seal", sa.String, nullable=False),
)

# The database itself refuses to approve one invoice number twice for a vendor.
sa.Index(
    "one_approval_per_invoice",
    invoices.c.vendor_gstin,
    invoices.c.number_key,
    unique=True,
    sqlite_where=invoices.c.status == "approved",
    postgresql_where=invoices.c.status == "approved",
)


def number_key(invoice_number: str) -> str:
    """'sbt/24-031' and 'SBT 24 031' are the same invoice."""
    return re.sub(r"[^A-Z0-9]", "", invoice_number.upper())


def connect(url: str | None = None) -> sa.Engine:
    url = url or config.database_url()
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        return sa.create_engine(url, connect_args={"timeout": 15})
    if config.personal() and "search_path=" in sa.make_url(url).query.get("options", ""):
        return sa.create_engine(url, poolclass=sa.pool.NullPool)
    return sa.create_engine(url, pool_pre_ping=True)


def create_tables(engine: sa.Engine) -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":  # two processes may start at the same moment
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(20261223)"))
        metadata.create_all(conn)
        add_missing_columns(conn)


def add_missing_columns(conn) -> None:
    """Brings an older database up to date. It only adds, so older code can still use it."""
    known = sa.inspect(conn)
    for table in metadata.sorted_tables:
        present = {c["name"] for c in known.get_columns(table.name)}
        for column in table.columns:
            if column.name not in present:
                kind = column.type.compile(conn.dialect)
                default = f" DEFAULT '{column.server_default.arg}'" if column.server_default else ""
                null = "" if column.nullable else " NOT NULL"
                conn.execute(sa.text(
                    f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}{default}{null}'))
