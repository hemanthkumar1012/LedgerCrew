import re

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]")


def check_character(first_14: str) -> str:
    total = 0
    for i, char in enumerate(first_14):
        product = ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return ALPHABET[(36 - total % 36) % 36]


def valid_gstin(gstin: str) -> bool:
    return bool(GSTIN.fullmatch(gstin)) and check_character(gstin[:14]) == gstin[14]


def same_state(a: str, b: str) -> bool:
    """The first two digits of a GSTIN are the state code."""
    return a[:2] == b[:2]
