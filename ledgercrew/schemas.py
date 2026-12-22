"""What each agent must return. Models fill these in; the rules in checks.py judge them."""

from typing import Literal

from pydantic import BaseModel, Field


class InvoiceLine(BaseModel):
    description: str
    quantity: int
    unit_price: float = Field(description="Price of one unit before tax, in rupees")
    amount: float = Field(description="Line amount before tax, in rupees")
    gst_rate: float = Field(description="GST percent, for example 18")


class Invoice(BaseModel):
    """The details written on an invoice."""

    invoice_number: str | None = None
    invoice_date: str | None = Field(None, description="YYYY-MM-DD")
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    buyer_gstin: str | None = None
    po_number: str | None = Field(None, description="Only if the invoice shows one")
    bank_account: str | None = None
    ifsc: str | None = None
    lines: list[InvoiceLine] = []
    taxable_total: float | None = None
    cgst: float = 0
    sgst: float = 0
    igst: float = 0
    total: float | None = None


class LineMatch(BaseModel):
    invoice_line: int = Field(description="Position on the invoice, starting at 1")
    # Not `int | None`: the Gemini converter drops null inside lists, which would force a guess.
    po_line: int = Field(description="line_no on the purchase order, or 0 if none fits")


class MatchReport(BaseModel):
    """Which purchase order, and which of its lines, this invoice is for."""

    po_number: str | None
    line_matches: list[LineMatch]
    sure: bool = Field(description="False if another order or line could also fit")
    reason: str


class Concern(BaseModel):
    what: str = Field(description="The problem in one plain sentence")
    evidence: str = Field(description="The value or tool result that shows it")


class RiskReport(BaseModel):
    """Signs that this invoice should not be paid without a person looking at it."""

    concerns: list[Concern] = []
    sure: bool
    reason: str


class Question(BaseModel):
    agent: Literal["matcher", "risk"]
    question: str = Field(description="One specific thing to look up or compare")


class Plan(BaseModel):
    """What to ask agents that were not sure. Leave questions empty to stop asking."""

    questions: list[Question] = []
    reason: str
