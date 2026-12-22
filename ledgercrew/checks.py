"""The rules. Plain code, no model.

Every check returns findings. One finding is enough to send the invoice to a person.
Models can add findings but can never remove one.
"""

import re
from collections import defaultdict
from datetime import date

from .db import number_key
from .gst import same_state, valid_gstin
from .money import numbers_in, rupees, to_paise

ROUNDING = 100  # suppliers may round a total to the nearest rupee

REQUIRED = {
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "supplier_gstin": "supplier GSTIN",
    "buyer_gstin": "buyer GSTIN",
    "bank_account": "bank account",
    "ifsc": "IFSC",
    "taxable_total": "taxable total",
    "total": "total",
}


def finding(code: str, message: str, mark: str | None = None) -> dict:
    """`mark` is text on the document that the website underlines."""
    return {"code": code, "message": message, "mark": mark}


def squash(text: str) -> str:
    return "".join(text.split()).upper()


def check_reading(invoice: dict, document: str) -> list[dict]:
    """Is everything there, and is every value really written on the document?"""
    found = []
    for field, label in REQUIRED.items():
        if invoice[field] in (None, ""):
            found.append(finding("missing", f"The {label} could not be read"))
    if not invoice["lines"]:
        found.append(finding("missing", "No invoice lines could be read"))

    page, numbers = squash(document), numbers_in(document)
    for field in ("invoice_number", "supplier_gstin", "buyer_gstin", "po_number",
                  "bank_account", "ifsc"):
        value = invoice[field]
        if value and squash(value) not in page:
            found.append(finding("not_on_document", f"{field} '{value}' is not on the document"))

    amounts = {f: invoice[f] for f in ("taxable_total", "cgst", "sgst", "igst", "total")}
    for i, line in enumerate(invoice["lines"], 1):
        for field in ("quantity", "unit_price", "amount"):
            amounts[f"line {i} {field}"] = line[field]
    for label, value in amounts.items():
        if value and to_paise(value) not in numbers:
            found.append(finding("not_on_document", f"{label} {value} is not on the document"))

    if invoice["invoice_date"]:
        try:
            date.fromisoformat(invoice["invoice_date"])
        except ValueError:
            found.append(finding("bad_date", f"'{invoice['invoice_date']}' is not a valid date"))
    return found


def check_amounts(invoice: dict) -> list[dict]:
    """Do the sums and the GST add up?"""
    found = []
    taxable = tax = 0
    for i, line in enumerate(invoice["lines"], 1):
        amount = to_paise(line["amount"])
        expected = line["quantity"] * to_paise(line["unit_price"])
        if line["quantity"] <= 0 or amount <= 0:
            found.append(finding("bad_line", f"Line {i} has a zero or negative value"))
        if amount != expected:
            found.append(finding(
                "bad_sum", f"Line {i} says {rupees(amount)} but it works out to {rupees(expected)}",
                line["description"],
            ))
        taxable += amount
        tax += round(amount * line["gst_rate"] / 100)

    cgst, sgst, igst = (to_paise(invoice[f]) for f in ("cgst", "sgst", "igst"))
    if invoice["taxable_total"] is not None and to_paise(invoice["taxable_total"]) != taxable:
        found.append(finding("bad_sum", f"The lines add up to {rupees(taxable)} before tax, "
                                        "not the taxable total shown"))
    if abs(cgst + sgst + igst - tax) > ROUNDING:
        found.append(finding("bad_gst", f"GST should be {rupees(tax)} but the invoice charges "
                                        f"{rupees(cgst + sgst + igst)}", "GST:"))
    if invoice["total"] is not None:
        shown = to_paise(invoice["total"])
        worked = taxable + cgst + sgst + igst
        if abs(shown - worked) > ROUNDING:
            found.append(finding(
                "bad_sum", f"The total says {rupees(shown)} but it works out to {rupees(worked)}",
                "\nTotal:",
            ))

    supplier, buyer = invoice["supplier_gstin"], invoice["buyer_gstin"]
    for label, gstin in (("supplier", supplier), ("buyer", buyer)):
        if gstin and not valid_gstin(gstin):
            found.append(finding("bad_gstin", f"The {label} GSTIN {gstin} is not a valid number",
                                 gstin))
    if supplier and buyer:
        # Usual rule. Exceptions exist (for example SEZ units), so a person decides those.
        if same_state(supplier, buyer) and igst:
            found.append(finding("gst_type", "Both are in the same state, so CGST and SGST are "
                                             "expected, but IGST is charged", "IGST:"))
        if not same_state(supplier, buyer) and (cgst or sgst):
            found.append(finding("gst_type", "The states are different, so IGST is expected, "
                                             "but CGST or SGST is charged", "CGST:"))
        if cgst != sgst:
            found.append(finding("gst_type", "CGST and SGST should be equal", "CGST:"))
    return found


def check_vendor(invoice: dict, vendor: dict | None, past: list[dict], case_id: str,
                 our_gstin: str) -> list[dict]:
    """Is this a vendor we know, with the same bank account, and not a repeat?"""
    found = []
    if invoice["buyer_gstin"] and invoice["buyer_gstin"] != our_gstin:
        found.append(finding("wrong_buyer", "The invoice is addressed to another company",
                             invoice["buyer_gstin"]))
    if vendor is None:
        return [*found, finding("unknown_vendor", "The supplier is not on the approved list",
                                 invoice["supplier_gstin"])]
    if not vendor["active"]:
        found.append(finding("inactive_vendor", "The supplier is marked inactive"))
    on_file = (squash(vendor["bank_account"]), squash(vendor["ifsc"]))
    shown = (squash(invoice["bank_account"] or ""), squash(invoice["ifsc"] or ""))
    if shown != on_file:
        found.append(finding(
            "bank_changed",
            f"The bank account ending {shown[0][-4:] or '(none)'} is not the one on file "
            f"(ending {on_file[0][-4:]}). Call the supplier on a known number before paying",
            invoice["bank_account"],
        ))

    for old in past:
        if old["case_id"] == case_id or old["status"] != "approved":
            continue
        if number_key(old["invoice_number"]) == number_key(invoice["invoice_number"] or ""):
            found.append(finding(
                "duplicate", f"Invoice {old['invoice_number']} was already approved "
                             f"for {old['total']}",
                invoice["invoice_number"],
            ))
        elif invoice["total"] is not None and old["total_paise"] == to_paise(invoice["total"]) \
                and old["invoice_date"] == invoice["invoice_date"]:
            found.append(finding(
                "possible_duplicate",
                f"Invoice {old['invoice_number']} has the same date and total",
                invoice["invoice_number"],
            ))
    return found


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower()))


def check_order(invoice: dict, report: dict, order: dict | None) -> tuple[list[dict], list[dict]]:
    """Compare with the purchase order. Returns findings and the quantities to bill.

    The matcher only says which line belongs to which. All comparing happens here.
    """
    if order is None:
        return [finding("no_order", "No matching purchase order was found")], []
    found = []
    if order["vendor_gstin"] != invoice["supplier_gstin"]:
        found.append(finding("wrong_order", f"{order['po_number']} belongs to another supplier"))
    if invoice["po_number"] and squash(invoice["po_number"]) != order["po_number"]:
        found.append(finding(
            "order_differs", f"The invoice shows {invoice['po_number']} but it was matched to "
                             f"{order['po_number']}",
            invoice["po_number"],
        ))

    order_lines = {row["line_no"]: row for row in order["lines"]}
    matches = {m["invoice_line"]: m["po_line"] for m in report["line_matches"]}
    if len(matches) != len(report["line_matches"]):
        found.append(finding("bad_match", "An invoice line was matched more than once"))
    billing, written_as = defaultdict(int), {}
    for i, line in enumerate(invoice["lines"], 1):
        target = order_lines.get(matches.get(i))
        if target is None:
            found.append(finding("not_ordered", f"Line {i} ({line['description']}) is not on "
                                                f"{order['po_number']}", line["description"]))
            continue
        billing[target["line_no"]] += line["quantity"]
        written_as[target["line_no"]] = line["description"]
        price = to_paise(line["unit_price"])
        if price > target["unit_price_paise"]:
            found.append(finding(
                "price", f"Line {i} charges {rupees(price)} each. "
                         f"The agreed price is {target['unit_price']}",
                line["description"],
            ))
        # Both checks catch a line that the matcher put on the wrong product. Without them, an
        # expensive product hides a price that is too high (found by evals/stress.py).
        elif price < target["unit_price_paise"] * 0.9:
            found.append(finding(
                "price_low", f"Line {i} charges {rupees(price)} each, far below the agreed "
                             f"{target['unit_price']}. It may be another product",
                line["description"],
            ))
        if not words(line["description"]) & words(target["description"]):
            found.append(finding(
                "other_product", f"Line {i} ({line['description']}) was matched to "
                                 f"'{target['description']}', but the names have nothing in common",
                line["description"],
            ))
        if line["gst_rate"] != target["gst_rate"]:
            found.append(finding("gst_rate", f"Line {i} has GST {line['gst_rate']:g}%. "
                                             f"The order has {target['gst_rate']:g}%",
                                 line["description"]))
    for line_no, quantity in billing.items():
        target = order_lines[line_no]
        left = target["received"] - target["already_billed"]
        if quantity > left:
            found.append(finding(
                "quantity", f"{quantity} of '{target['description']}' billed, but only {left} "
                            "are received and not yet billed",
                written_as[line_no],
            ))
    return found, [{"line_no": n, "quantity": q} for n, q in billing.items()]
