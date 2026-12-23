"""Purchase register readers: Tally voucher XML, CSV and Excel."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from xml.etree.ElementTree import Element, ParseError

import pandas as pd
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from recon.clean import parse_paise
from recon.mapping import find_header, propose_mapping, require_complete
from recon.records import IngestError, ReadResult

_CREDIT_WORDS = re.compile(r"credit|debit\s*note|return|^c(r)?n$", re.I)


def read_books(content: bytes, filename: str, mapping: dict[str, str] | None = None) -> ReadResult:
    name = filename.lower()
    if name.endswith(".xml"):
        result = _read_tally(content)
    elif name.endswith((".csv", ".txt", ".xlsx")):
        result = _read_table(load_grid(content, name), mapping)
    else:
        raise IngestError("Purchase books must be a .xml (Tally), .csv or .xlsx file.")
    if not result.lines:
        raise IngestError("The purchase books have no readable invoices.")
    return result


def load_grid(content: bytes, name: str) -> pd.DataFrame:
    """Every cell as text, with no assumption about which row is the header."""
    if name.lower().endswith(".xlsx"):
        try:
            grid = pd.read_excel(io.BytesIO(content), header=None, dtype=object)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            raise IngestError("The Excel file cannot be opened.") from exc
        return grid.astype(object).where(grid.notna(), "").map(str)
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise IngestError("The CSV file uses an unknown text encoding.")
    # Title lines above the header have fewer cells, which pandas' own parser rejects.
    delimiter = max(",;\t|", key=text[:4000].count)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    width = max((len(r) for r in rows), default=0)
    return pd.DataFrame([r + [""] * (width - len(r)) for r in rows], dtype=object)


def _read_table(grid: pd.DataFrame, mapping: dict[str, str] | None) -> ReadResult:
    header_row, headers = find_header(grid)
    proposal = propose_mapping(headers, grid.iloc[header_row + 1 :])
    chosen = {**proposal, **{k: v for k, v in (mapping or {}).items() if v}}
    unknown = sorted(set(chosen.values()) - set(headers))
    if unknown:
        raise IngestError(f"Mapped column not in the file: {', '.join(unknown)}.")
    require_complete(chosen, headers)
    result = ReadResult(mapping=chosen)
    position = {field: headers.index(column) for field, column in chosen.items()}
    for offset, row in enumerate(grid.iloc[header_row + 1 :].itertuples(index=False)):
        raw: dict[str, object] = {f: row[p] for f, p in position.items()}
        has_id = str(raw.get("doc_no", "")).strip() or str(raw.get("supplier_gstin", "")).strip()
        if not has_id:  # blank rows and the "Grand Total" line
            continue
        raw["doc_type"] = "CN" if _CREDIT_WORDS.search(str(raw.get("doc_type", ""))) else "INV"
        result.add("books", f"row {header_row + 2 + offset}", raw)
    return result


def _text(node: Element, *tags: str) -> str:
    for tag in tags:
        found = node.findtext(tag)
        if found and found.strip():
            return found.strip()
    return ""


def _keep_legal_reference(match: re.Match[bytes]) -> bytes:
    body = match[1].decode().lower()
    code = int(body[1:], 16) if body.startswith("x") else int(body)
    return match[0] if code >= 32 or code in (9, 10, 13) else b""


def _read_tally(content: bytes) -> ReadResult:
    """Read purchase and debit-note vouchers. Tax heads come from the ledger names."""
    # Tally writes control characters such as &#4; which XML 1.0 forbids.
    cleaned = re.sub(rb"(?i)&#(x[0-9a-f]+|\d+);", _keep_legal_reference, content)
    try:
        root = ElementTree.fromstring(cleaned)
    except (ParseError, DefusedXmlException) as exc:
        raise IngestError("The Tally file is not valid XML.") from exc
    result = ReadResult()
    for n, voucher in enumerate(root.iter("VOUCHER"), 1):
        kind = voucher.get("VCHTYPE") or _text(voucher, "VOUCHERTYPENAME")
        is_return = "debit note" in kind.lower()  # goods returned: reduces the credit
        if "purchase" not in kind.lower() and not is_return:
            continue
        party = _text(voucher, "PARTYLEDGERNAME", "PARTYNAME")
        money = {"taxable": 0, "igst": 0, "cgst": 0, "sgst": 0, "cess": 0}
        entries = voucher.findall("ALLLEDGERENTRIES.LIST") + voucher.findall("LEDGERENTRIES.LIST")
        for entry in entries:
            ledger = _text(entry, "LEDGERNAME")
            if ledger == party or re.search(r"round(ing|ed)?\s*-?\s*off", ledger, re.I):
                continue
            head = next(
                (h for h in ("igst", "cgst", "sgst", "cess") if h in ledger.lower()),
                "sgst" if "utgst" in ledger.lower() else "taxable",
            )
            money[head] += abs(parse_paise(_text(entry, "AMOUNT")) or 0)
        result.add(
            "books",
            f"voucher {_text(voucher, 'VOUCHERNUMBER') or n}",
            {
                "supplier_gstin": _text(voucher, "PARTYGSTIN"),
                "supplier_name": party,
                "doc_no": _text(voucher, "REFERENCE", "VOUCHERNUMBER"),
                "doc_type": "CN" if is_return else "INV",
                "doc_date": _text(voucher, "REFERENCEDATE", "DATE"),
                **{k: f"{v / 100:.2f}" for k, v in money.items()},
            },
        )
    return result
