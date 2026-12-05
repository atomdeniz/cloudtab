import re
from decimal import Decimal, InvalidOperation

SYMBOLS = {"€": "EUR", "$": "USD", "₺": "TRY", "£": "GBP", "TL": "TRY", "US$": "USD"}
CODES = {"EUR", "USD", "TRY", "GBP", "CHF", "PLN", "CZK", "SEK", "NOK", "DKK", "CAD", "AUD", "JPY", "INR", "BRL"}

_NUM = r"\d{1,3}(?:[.,' ]\d{3})*(?:[.,]\d{1,4})?|\d+(?:[.,]\d{1,4})?"
_CUR = r"US\$|€|\$|₺|£|TL|[A-Z]{3}"
MONEY_RE = re.compile(rf"(?:(?P<pre>{_CUR})\s?(?P<a>{_NUM})|(?P<b>{_NUM})\s?(?P<post>{_CUR}))(?![\w])")


def parse_number(s: str, decimal: str | None = None) -> Decimal | None:
    """Parse 1,234.56 / 1.234,56 / 18,83 / 13.15 / 1 234,56; pass `decimal` when the format is known."""
    s = s.strip().replace(" ", " ").replace("'", "").replace(" ", "")
    if not s:
        return None
    last_dot, last_comma = s.rfind("."), s.rfind(",")
    if decimal:
        dec = decimal
    elif last_dot >= 0 and last_comma >= 0:
        dec = "." if last_dot > last_comma else ","
    elif last_comma >= 0:
        # a lone comma followed by exactly 3 digits is a thousands separator
        dec = "," if len(s) - last_comma - 1 != 3 else ""
    elif last_dot >= 0:
        dec = "." if len(s) - last_dot - 1 != 3 or s.count(".") == 1 and len(s) <= 5 else ""
    else:
        dec = ""
    thou = {".", ","} - {dec}
    for t in thou:
        s = s.replace(t, "")
    if dec:
        s = s.replace(dec, ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def currency_of(token: str | None) -> str | None:
    if not token:
        return None
    if token in SYMBOLS:
        return SYMBOLS[token]
    return token if token in CODES else None


def find_money(text: str) -> list[tuple[Decimal, str]]:
    out = []
    for m in MONEY_RE.finditer(text):
        cur = currency_of(m.group("pre") or m.group("post"))
        num = parse_number(m.group("a") or m.group("b") or "")
        if cur and num is not None:
            out.append((num, cur))
    return out


def first_money(text: str) -> tuple[Decimal, str] | None:
    found = find_money(text)
    return found[0] if found else None
