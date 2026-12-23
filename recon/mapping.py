"""Schema mapping: work out which customer column holds which field.

Header names and the values underneath both count, because customers rename headers but
a GSTIN always looks like a GSTIN.
"""

from __future__ import annotations

import re

import pandas as pd

from recon.clean import GSTIN_PATTERN, clean_gstin, parse_date
from recon.records import IngestError

REQUIRED = ("supplier_gstin", "doc_no", "doc_date", "taxable")
TAX_FIELDS = ("igst", "cgst", "sgst")
FIELDS = (*REQUIRED, *TAX_FIELDS, "cess", "supplier_name", "doc_type")

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "supplier_gstin": (
        "supplier gstin",
        "vendor gstin",
        "party gstin",
        "gstin",
        "gstin uin",
        "gst no",
        "gst number",
        "gstin of supplier",
        "gst reg no",
        "vendor tax id",
    ),
    "doc_no": (
        "invoice no",
        "invoice number",
        "bill no",
        "bill number",
        "supplier invoice no",
        "vendor invoice no",
        "document no",
        "doc no",
        "inv no",
        "reference",
        "ref no",
    ),
    "doc_date": (
        "invoice date",
        "bill date",
        "supplier invoice date",
        "vendor invoice date",
        "document date",
        "doc date",
        "inv date",
        "date",
    ),
    "taxable": (
        "taxable value",
        "taxable amount",
        "taxable",
        "basic amount",
        "assessable value",
        "net amount",
        "base amount",
        "taxable amt",
    ),
    "igst": ("igst", "igst amount", "integrated tax", "igst amt", "input igst"),
    "cgst": ("cgst", "cgst amount", "central tax", "cgst amt", "input cgst"),
    "sgst": (
        "sgst",
        "sgst amount",
        "state tax",
        "sgst utgst",
        "state ut tax",
        "sgst amt",
        "input sgst",
    ),
    "cess": ("cess", "cess amount", "cess amt"),
    "supplier_name": (
        "supplier name",
        "vendor name",
        "party name",
        "supplier",
        "vendor",
        "party",
        "particulars",
        "trade name",
    ),
    "doc_type": ("document type", "doc type", "voucher type", "vch type", "type"),
}


def _tokens(header: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z]+", header.lower().replace("no.", "no ")))


def _header_score(header: str, field: str) -> float:
    tokens = _tokens(header)
    if not tokens or "rate" in tokens or "%" in header:
        return 0.0
    best = 0.0
    for synonym in _SYNONYMS[field]:
        other = _tokens(synonym)
        best = max(best, len(tokens & other) / len(tokens | other))
    return best


def find_header(grid: pd.DataFrame) -> tuple[int, list[str]]:
    """The header is the row, among the first 20, that names the most fields."""
    best_row, best_hits = -1, 0
    for i in range(min(20, len(grid))):
        cells = [str(c).strip() for c in grid.iloc[i]]
        hits = sum(any(_header_score(c, f) >= 0.6 for c in cells) for f in FIELDS)
        if hits > best_hits:
            best_row, best_hits = i, hits
    if best_hits < 3:
        raise IngestError("Could not find a header row with invoice columns.")
    seen: dict[str, int] = {}
    headers = []
    for cell in (str(c).strip() for c in grid.iloc[best_row]):
        seen[cell] = seen.get(cell, 0) + 1
        headers.append(cell if seen[cell] == 1 else f"{cell} ({seen[cell]})")
    return best_row, headers


def propose_mapping(headers: list[str], body: pd.DataFrame) -> dict[str, str]:
    sample = body.head(50)
    scores: list[tuple[float, str, str]] = []
    for index, header in enumerate(headers):
        values = [str(v) for v in sample.iloc[:, index] if str(v).strip()] if len(sample) else []
        gstins = sum(bool(GSTIN_PATTERN.match(clean_gstin(v))) for v in values)
        # Plain numbers are skipped: invoice 45123 is also a valid Excel date.
        dates = sum(not v.strip().isdigit() and parse_date(v) is not None for v in values)
        looks_gstin = bool(values) and gstins / len(values) > 0.6
        looks_date = bool(values) and dates / len(values) > 0.6
        for field in FIELDS:
            score = _header_score(header, field)
            if field == "supplier_gstin":
                score += 0.5 if looks_gstin else -0.5
            elif looks_gstin:
                score = 0.0
            if field == "doc_date":
                score += 0.3 if looks_date else -0.5
            elif looks_date and field in ("doc_no", "taxable"):
                score = 0.0
            if score >= 0.45:
                scores.append((score, field, header))
    mapping: dict[str, str] = {}
    for _score, field, header in sorted(scores, key=lambda s: (-s[0], headers.index(s[2]))):
        if field not in mapping and header not in mapping.values():
            mapping[field] = header
    return mapping


def missing_fields(mapping: dict[str, str]) -> list[str]:
    missing = [f for f in REQUIRED if f not in mapping]
    if not any(f in mapping for f in TAX_FIELDS):
        missing.append("igst, cgst or sgst")
    return missing


def require_complete(mapping: dict[str, str], headers: list[str]) -> None:
    missing = missing_fields(mapping)
    if missing:
        raise IngestError(
            f"Could not map: {', '.join(missing)}. Columns found: {', '.join(headers)}. "
            "Pass a mapping for the missing fields."
        )
