"""Money is kept as whole paise, so sums are exact."""

import re
from decimal import ROUND_HALF_UP, Decimal

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def to_paise(value) -> int:
    text = str(value).replace(",", "")
    return int((Decimal(text) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rupees(paise: int) -> str:
    """12345678 -> ₹1,23,456.78 (Indian grouping)."""
    sign = "-" if paise < 0 else ""
    whole, part = divmod(abs(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join([*groups, tail])}.{part:02d}"


def numbers_in(text: str) -> set[int]:
    """Every number written in a text, in paise."""
    return {to_paise(n) for n in NUMBER.findall(text)}
