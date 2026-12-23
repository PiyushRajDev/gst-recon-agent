"""Tools the agent can call. All of them only read the run's database.

Supplier names and invoice numbers come from uploaded files, so they may contain text
aimed at the model. That text can at worst produce a wrong answer: no tool can write,
send a message, or reach another customer's run.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from recon import engine
from recon.report import draft_followup

MAX_ROWS = 100
MAX_SECONDS = 3.0
_ALLOWED = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}

SQL_GUIDE = """Views and tables (every money column is integer paise; divide by 100.0 for rupees):
reconciliation(books_id, gstr_id, status, confidence, supplier_gstin, supplier_name, doc_no,
  doc_date, doc_type, books_tax, gstr_gstin, gstr_doc_no, gstr_doc_date, gstr_tax, itc_reason,
  claimable)
exceptions = reconciliation without MATCHED, plus at_risk, not_booked, reversal_due, action
supplier_risk(supplier_gstin, supplier_name, exceptions, at_risk, not_booked, risk_rank)
invoices(id, source, row_refs, supplier_gstin, supplier_name, doc_no, doc_type, doc_date,
  taxable, igst, cgst, sgst, cess, tax, itc_available, itc_reason)
issues(source, row_ref, severity, code, message)"""

DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_summary",
        "description": "Totals for the run in rupees, with document counts and credit at risk "
        "by status. Call this first.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_exceptions",
        "description": "Unmatched or mismatched documents, largest amount first, in rupees, "
        "each with the suggested action.",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": [s for s in engine.STATUSES if s != "MATCHED"],
                },
                "supplier_gstin": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
        },
    },
    {
        "name": "list_suppliers",
        "description": "Suppliers ranked by credit at risk, in rupees.",
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        },
    },
    {
        "name": "run_sql",
        "description": "Run one read-only SQLite SELECT for anything the other tools do not "
        "cover, including any sum or count you want to state. " + SQL_GUIDE,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "draft_supplier_message",
        "description": "Draft an email asking one supplier to report or correct documents. "
        "It is only a draft; nothing is sent.",
        "input_schema": {
            "type": "object",
            "properties": {"supplier_gstin": {"type": "string"}},
            "required": ["supplier_gstin"],
        },
    },
]


def run_sql(db: sqlite3.Connection, query: str) -> dict[str, Any]:
    """Run a model-written query under an allow-list, a row cap and a time limit."""
    deadline = time.monotonic() + MAX_SECONDS
    db.set_authorizer(
        lambda action, *_: sqlite3.SQLITE_OK if action in _ALLOWED else sqlite3.SQLITE_DENY
    )
    db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    try:
        cursor = db.execute(query)
        rows = cursor.fetchmany(MAX_ROWS + 1)
    finally:
        db.set_authorizer(None)
        db.set_progress_handler(None, 0)
    return {
        "columns": [c[0] for c in cursor.description or []],
        "rows": [list(r) for r in rows[:MAX_ROWS]],
        "truncated": len(rows) > MAX_ROWS,
    }


def call(db: sqlite3.Connection, name: str, args: dict[str, Any]) -> tuple[str, bool]:
    """Run a tool. Returns its text and whether it failed, so the model can correct itself."""
    handlers: dict[str, Callable[[], Any]] = {
        "get_summary": lambda: engine.summary(db),
        "list_exceptions": lambda: engine.list_exceptions(
            db,
            args.get("status"),
            args.get("supplier_gstin"),
            max(1, min(int(args.get("limit", 20)), 50)),
        ),
        "list_suppliers": lambda: engine.list_suppliers(
            db, max(1, min(int(args.get("limit", 10)), 50))
        ),
        "run_sql": lambda: run_sql(db, str(args["query"])),
        "draft_supplier_message": lambda: draft_followup(db, str(args["supplier_gstin"])),
    }
    if name not in handlers:
        return f"Unknown tool: {name}", True
    try:
        return json.dumps(handlers[name](), ensure_ascii=False), False
    except (sqlite3.Error, sqlite3.Warning, KeyError, ValueError, TypeError) as exc:
        return f"{type(exc).__name__}: {exc}", True
