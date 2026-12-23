"""Outputs a finance team takes away: supplier messages and an Excel workbook."""

from __future__ import annotations

import io
import sqlite3
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from recon import engine
from recon.clean import format_inr

_ASKS = {
    "MISSING_IN_2B": "not in our GSTR-2B. Please report it in your GSTR-1.",
    "VALUE_MISMATCH": "reported with a different tax amount. Please check it against your copy.",
    "TAX_HEAD_MISMATCH": "reported under a different tax head (IGST or CGST/SGST). Please check.",
}
_EXPORT_COLUMNS = (
    "status", "confidence", "supplier_gstin", "supplier_name", "doc_no", "doc_date", "doc_type",
    "books_tax", "gstr_doc_no", "gstr_doc_date", "gstr_tax", "claimable", "at_risk",
    "not_booked", "reversal_due", "action", "itc_reason",
)  # fmt: skip


def draft_followup(db: sqlite3.Connection, supplier_gstin: str) -> dict[str, Any]:
    """Email text for the items this supplier can fix. Internal book errors are left out."""
    rows = db.execute(
        f"""SELECT * FROM exceptions WHERE supplier_gstin = ?
            AND status IN ({", ".join("?" * len(_ASKS))}) ORDER BY doc_date, doc_no""",
        (supplier_gstin, *_ASKS),
    ).fetchall()
    if not rows:
        raise ValueError(f"Nothing to ask supplier {supplier_gstin} about.")
    buyer = db.execute("SELECT buyer FROM run").fetchone()["buyer"]
    lines = []
    for r in rows:
        theirs = f", reported tax {format_inr(r['gstr_tax'])}" if r["gstr_tax"] is not None else ""
        lines.append(
            f"- {r['doc_no']} dated {r['doc_date']}, tax in our books "
            f"{format_inr(r['books_tax'])}{theirs}: {_ASKS[r['status']]}"
        )
    name = rows[0]["supplier_name"] or supplier_gstin
    count = f"{len(rows)} invoice{'s' if len(rows) > 1 else ''}"
    body = (
        f"Hello {name} team,\n\nWe are matching our purchases with GSTR-2B"
        f"{f' for {buyer}' if buyer else ''} and need your help with {count}. "
        "We cannot claim the tax credit until they match.\n\n" + "\n".join(lines) + "\n\n"
        "If any of these are already corrected, please send us the filing date and period.\n\n"
        "Thank you"
    )
    return {
        "supplier_gstin": supplier_gstin,
        "supplier_name": name,
        "documents": len(rows),
        "subject": f"GST credit: {count} to check",
        "body": body,
    }


def _safe(value: Any) -> Any:
    """Stop uploaded text such as '=HYPERLINK(...)' from running as a formula in Excel."""
    return f"'{value}" if isinstance(value, str) and value[:1] in "=+-@\t\r" and value else value


def _sheet(
    book: Workbook, title: str, columns: tuple[str, ...], rows: list[dict[str, Any]]
) -> None:
    sheet = book.create_sheet(title)
    sheet.append([c.replace("_", " ").capitalize() for c in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([_safe(row[c]) for c in columns])
    for i, column in enumerate(columns, 1):
        letter = get_column_letter(i)
        widest = max([len(column), *(len(str(r[column] or "")) for r in rows[:200])])
        sheet.column_dimensions[letter].width = min(widest + 3, 60)
        if column in engine.MONEY:
            for cell in sheet[letter][1:]:
                cell.number_format = "#,##0.00"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def to_excel(db: sqlite3.Connection) -> bytes:
    book = Workbook()
    front = book.active
    assert front is not None
    front.title = "Summary"
    totals = engine.summary(db)
    for key in ("buyer", "period", "books_documents", "gstr2b_documents", "books_tax",
                "claimable", "at_risk", "rounding", "not_booked", "reversal_due",
                "rows_left_out", "warnings"):  # fmt: skip
        front.append([key.replace("_", " ").capitalize(), _safe(totals[key])])
    front.append([])
    front.append(["Status", "Documents", "Credit at risk"])
    for row in totals["by_status"]:
        front.append([row["status"], row["documents"], row["at_risk"]])
    front.column_dimensions["A"].width = 26
    front.column_dimensions["B"].width = 20
    everything = engine.list_exceptions(db, limit=1_000_000)["rows"]
    _sheet(book, "Exceptions", _EXPORT_COLUMNS, everything)
    suppliers = engine.list_suppliers(db, 1_000_000)
    _sheet(book, "Suppliers", ("supplier_gstin", "supplier_name", "exceptions", "at_risk",
                               "not_booked"), suppliers)  # fmt: skip
    _sheet(book, "Data issues", ("source", "row_ref", "severity", "code", "message"),
           engine.list_issues(db, 1_000_000))  # fmt: skip
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
