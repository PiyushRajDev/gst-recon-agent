"""GSTR-2B JSON reader.

The portal nests documents under data.docdata, and third-party downloads often drop one
of those levels, so the reader looks for the first level that holds a b2b or cdnr table.
Amendment tables (b2ba, cdnra), ISD and import tables are reported as not read.
"""

from __future__ import annotations

import json
from typing import Any

from recon.records import IngestError, Issue, ReadResult

_SKIPPED = ("b2ba", "cdnra", "isd", "isda", "impg", "impgsez", "ecom", "ecoma")


def _find_tables(node: Any, depth: int = 0) -> dict[str, Any] | None:
    if not isinstance(node, dict) or depth > 4:
        return None
    if isinstance(node.get("b2b"), list) or isinstance(node.get("cdnr"), list):
        return node
    ordered = [node.get("docdata"), node.get("data"), *node.values()]
    return next((found for n in ordered if (found := _find_tables(n, depth + 1))), None)


def _amounts(doc: dict[str, Any]) -> dict[str, Any]:
    """Invoice totals, or the sum of item rows in exports that only carry items."""
    if "txval" in doc:
        return {k: doc.get(k, 0) for k in ("txval", "igst", "cgst", "sgst", "cess")}
    totals: dict[str, Any] = dict.fromkeys(("txval", "igst", "cgst", "sgst", "cess"), 0.0)
    for item in doc.get("items") or []:
        for key in totals:
            totals[key] += float(item.get(key) or 0)
    return totals


def read_gstr2b(content: bytes) -> ReadResult:
    try:
        payload = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IngestError("The GSTR-2B file is not valid JSON.") from exc
    tables = _find_tables(payload)
    if tables is None:
        raise IngestError("No b2b or cdnr table found. Is this a GSTR-2B JSON download?")
    result = ReadResult()
    for table, docs_key, number_key in (("b2b", "inv", "inum"), ("cdnr", "nt", "ntnum")):
        for s, supplier in enumerate(tables.get(table) or []):
            for d, doc in enumerate(supplier.get(docs_key) or []):
                money = _amounts(doc)
                is_credit = table == "cdnr" and str(doc.get("typ", "C")).upper().startswith("C")
                result.add(
                    "gstr2b",
                    f"{table}[{s}].{docs_key}[{d}]",
                    {
                        "supplier_gstin": supplier.get("ctin"),
                        "supplier_name": supplier.get("trdnm"),
                        "doc_no": doc.get(number_key),
                        "doc_type": "CN" if is_credit else "INV",
                        "doc_date": doc.get("dt"),
                        "taxable": money["txval"],
                        "igst": money["igst"],
                        "cgst": money["cgst"],
                        "sgst": money["sgst"],
                        "cess": money["cess"],
                    },
                    itc_available=0 if str(doc.get("itcavl", "Y")).upper() == "N" else 1,
                    itc_reason=str(doc.get("rsn") or ""),
                )
    for name in _SKIPPED:
        if tables.get(name):
            result.issues.append(
                Issue("gstr2b", name, "warning", "TABLE_NOT_READ", f"Table {name} is not read.")
            )
    if not result.lines:
        raise IngestError("The GSTR-2B file has no readable invoices.")
    return result
