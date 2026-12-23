"""Turn the text that accounting exports contain into comparable values.

Money is held as integer paise everywhere. Floats would make "is this within one
rupee?" depend on rounding noise once thousands of rows are summed.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

GSTIN_PATTERN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y%m%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%b-%y",
    "%d-%m-%y",
    "%d/%m/%y",
)


def gstin_check_digit(first14: str) -> str:
    """Check character of a GSTIN: weights 1,2,1,2..., base-36 digit sums, mod 36."""
    total = 0
    for i, char in enumerate(first14):
        product = _CHARS.index(char) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def clean_gstin(value: object) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(value or "").upper())


def is_valid_gstin(gstin: str) -> bool:
    return bool(GSTIN_PATTERN.match(gstin)) and gstin_check_digit(gstin[:14]) == gstin[14]


def parse_paise(value: object) -> int | None:
    """Parse '1,23,456.50', '₹ 500', '(250.00)' or '99.00 Cr'. Blank is 0, junk is None."""
    text = str(value if value is not None else "").strip()
    if text.lower() in {"", "nan", "none", "-"}:
        return 0
    negative = (text.startswith("(") and text.endswith(")")) or bool(
        re.search(r"cr\.?$", text, re.I)
    )
    text = re.sub(r"(?i)rs\.?|inr|₹|[,\s()]|(cr|dr)\.?$", "", text)
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    paise = int((amount * 100).to_integral_value(rounding="ROUND_HALF_UP"))
    return -abs(paise) if negative else paise


def parse_date(value: object) -> str | None:
    """Return an ISO date. Slashed dates are read day first, as Indian books write them."""
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    text = str(value or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    if re.fullmatch(r"[3-5]\d{4}(\.0)?", text):  # Excel serial date, 1982 to 2064
        return (date(1899, 12, 30) + timedelta(days=int(float(text)))).isoformat()
    return None


def doc_key(value: object) -> str:
    """Comparable form of an invoice number: 'inv-0042', 'INV/42' and 'INV 042' agree."""
    groups = re.findall(r"[A-Z]+|\d+", str(value or "").upper())
    return "".join(g.lstrip("0") or "0" if g.isdigit() else g for g in groups)


def doc_compact(value: object) -> str:
    """Letters and digits only. Catches 'SU26270042' for 'SU/2627/0042', where removing the
    slashes hides which zeros were leading ones and doc_key therefore differs."""
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def doc_serial(value: object) -> str:
    """Last run of digits, which survives when a prefix or financial year is left out."""
    digits = re.findall(r"\d+", str(value or ""))
    return (digits[-1].lstrip("0") or "0") if digits else ""


def edit_distance(a: str, b: str, limit: int = 3) -> int:
    """Edit distance counting a swap of neighbours as one edit. Stops early above limit."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before: list[int] = []
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            cost = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cost = min(cost, before[j - 2] + 1)
            current.append(cost)
        if min(current) > limit:
            return limit + 1
        before, previous = previous, current
    return previous[-1]


def rupees(paise: int | None) -> float:
    return round((paise or 0) / 100, 2)


def format_inr(paise: int) -> str:
    """Indian digit grouping: 12345678 paise becomes '₹1,23,456.78'."""
    sign = "-" if paise < 0 else ""
    whole, fraction = divmod(abs(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    while head:
        tail = f"{head[-2:]},{tail}"
        head = head[:-2]
    return f"{sign}₹{tail}.{fraction:02d}"
