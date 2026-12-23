"""Check that every rupee amount in an answer came from a tool result.

A wrong figure in a tax answer costs real money and looks exactly like a right one, so
the check is done in code rather than asked for in the prompt.
"""

from __future__ import annotations

import re

_AMOUNT = re.compile(
    r"(?:₹|\bRs\.?|\bINR)\s*(-?[\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr\b|l\b|k\b)?", re.I
)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_UNITS = {"l": 1e5, "c": 1e7, "k": 1e3}


def numbers_in(text: str, paise: bool = False) -> set[float]:
    """Every number in a tool result. SQL results are in paise, so both readings count."""
    values = {abs(float(n.replace(",", ""))) for n in _NUMBER.findall(text)}
    return values | {v / 100 for v in values} if paise else values


def unsupported_amounts(answer: str, seen: set[float]) -> list[str]:
    """Amounts in the answer that match no tool result at the precision they are written in."""
    missing = []
    for match in _AMOUNT.finditer(answer):
        digits = match[1].replace(",", "").lstrip("-")
        unit = _UNITS[match[2][0].lower()] if match[2] else 1.0
        decimals = len(digits.partition(".")[2])
        slack = 0.5 * 10**-decimals * unit + 1e-6
        value = float(digits) * unit
        if not any(abs(value - s) <= slack for s in seen):
            missing.append(match[0].strip())
    return missing
