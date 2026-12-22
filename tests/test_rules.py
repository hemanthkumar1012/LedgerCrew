import copy
from pathlib import Path

import pytest

from ledgercrew import checks
from ledgercrew.gst import valid_gstin
from ledgercrew.money import numbers_in, rupees, to_paise
from ledgercrew.offline import ScriptedModel

TEXT = (Path(__file__).parent.parent / "samples" / "01_clean.txt").read_text(encoding="utf-8")


@pytest.fixture
def invoice():
    return copy.deepcopy(ScriptedModel().read(TEXT, [])[0][1])


def codes(findings):
    return {f["code"] for f in findings}


def test_money():
    assert to_paise("1,18,000.50") == 11800050
    assert to_paise(0.1) + to_paise(0.2) == to_paise(0.3)
    assert rupees(12345678) == "₹1,23,456.78"
    assert rupees(99900) == "₹999.00"
    assert numbers_in("Total: 1,000.00 for 4") == {100000, 400}


def test_gstin_check_character():
    assert valid_gstin("27AAPFU0939F1ZV")  # a commonly published example number
    assert not valid_gstin("27AAPFU0939F1ZW")
    assert not valid_gstin("27AAPFU0993F1ZV")  # two digits swapped
    assert not valid_gstin("")


def test_good_invoice_has_no_findings(invoice):
    assert checks.check_reading(invoice, TEXT) == []
    assert checks.check_amounts(invoice) == []


@pytest.mark.parametrize("field, value", [
    ("total", 13689.0), ("bank_account", "000011112223"), ("invoice_number", "SS/26/999"),
    ("po_number", "PO-9999"),
])
def test_invented_value_is_caught(invoice, field, value):
    invoice[field] = value
    assert "not_on_document" in codes(checks.check_reading(invoice, TEXT))


def test_missing_value_is_caught(invoice):
    invoice["bank_account"] = None
    assert "missing" in codes(checks.check_reading(invoice, TEXT))


def test_wrong_line_amount(invoice):
    invoice["lines"][0]["amount"] += 100
    assert "bad_sum" in codes(checks.check_amounts(invoice))


def test_wrong_gst_amount(invoice):
    invoice["cgst"] = invoice["sgst"] = 1200
    invoice["total"] = 11600 + 2400
    assert codes(checks.check_amounts(invoice)) == {"bad_gst"}


def test_two_lines_on_one_order_line_are_added_up(invoice):
    order = {"po_number": "PO-1001", "vendor_gstin": invoice["supplier_gstin"], "lines": [
        {"line_no": 1, "description": "Paper", "received": 45, "already_billed": 0,
         "unit_price_paise": 25000, "unit_price": "₹250.00", "gst_rate": 18}]}
    invoice["lines"] = [invoice["lines"][0], dict(invoice["lines"][0], quantity=10)]
    report = {"line_matches": [{"invoice_line": n, "po_line": 1} for n in (1, 2)]}
    found, quantities = checks.check_order(invoice, report, order)
    assert codes(found) == {"quantity"}
    assert quantities == [{"line_no": 1, "quantity": 50}]


def test_line_that_fits_nothing_is_not_billed(invoice):
    order = {"po_number": "PO-1001", "vendor_gstin": invoice["supplier_gstin"], "lines": []}
    report = {"line_matches": [{"invoice_line": n, "po_line": 0} for n in (1, 2)]}
    found, quantities = checks.check_order(invoice, report, order)
    assert codes(found) == {"not_ordered"}
    assert quantities == []


def test_line_on_the_wrong_product(invoice):
    """An overpriced pen must not hide behind the price of an expensive monitor."""
    order = {"po_number": "PO-1001", "vendor_gstin": invoice["supplier_gstin"], "lines": [
        {"line_no": 1, "description": "24 inch monitor", "received": 99, "already_billed": 0,
         "unit_price_paise": 900000, "unit_price": "₹9,000.00", "gst_rate": 18}]}
    invoice["lines"] = invoice["lines"][1:]
    report = {"line_matches": [{"invoice_line": 1, "po_line": 1}]}
    found, _ = checks.check_order(invoice, report, order)
    assert codes(found) == {"price_low", "other_product"}
