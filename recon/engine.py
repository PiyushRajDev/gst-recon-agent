"""Load both sides into SQL, match them in passes from strictest to loosest, and report."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from recon.clean import doc_compact, doc_key, doc_serial, edit_distance, rupees
from recon.records import Issue, Line, ReadResult

SQL_DIR = Path(__file__).parent / "sql"
TOLERANCE_PAISE = 100  # suppliers and buyers round to the rupee differently

# Order matters: a document claimed by a strict rule is not offered to a looser one.
PASSES = (
    ("EXACT", "10_exact.sql"),
    ("EXACT", "11_exact_no_separators.sql"),
    ("SAME_DOC", "20_same_doc.sql"),
    ("DOC_NO_VARIANT", "30_doc_no_variant.sql"),
    ("GSTIN_TYPO", "40_gstin_typo.sql"),
)
STATUSES = (
    "MATCHED", "VALUE_MISMATCH", "TAX_HEAD_MISMATCH", "DOC_NO_MISMATCH", "GSTIN_MISMATCH",
    "DUPLICATE_IN_BOOKS", "ITC_BLOCKED", "MISSING_IN_2B", "MISSING_IN_BOOKS",
)  # fmt: skip
MONEY = ("books_tax", "gstr_tax", "claimable", "at_risk", "not_booked", "reversal_due")


def connect(path: str | Path, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        # The API opens and uses a connection in different worker threads, one at a time.
        uri = f"{Path(path).resolve().as_uri()}?mode=ro"
        db = sqlite3.connect(uri, uri=True, check_same_thread=False)
    else:
        db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.create_function("EDIT_DISTANCE", 2, edit_distance, deterministic=True)
    return db


def _sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def _staging_rows(lines: Iterable[Line]) -> Iterator[tuple[Any, ...]]:
    for x in lines:
        yield (
            x.source, x.row_ref, x.supplier_gstin, x.supplier_name, x.doc_no, doc_key(x.doc_no),
            doc_compact(x.doc_no), doc_serial(x.doc_no), x.doc_type, x.doc_date, x.taxable,
            x.igst, x.cgst, x.sgst,
            x.cess, x.itc_available, x.itc_reason,
        )  # fmt: skip


def reconcile(
    path: str | Path, books: ReadResult, gstr2b: ReadResult, buyer: str = "", period: str = ""
) -> None:
    """Build a new run database at `path`."""
    issues: list[Issue] = [*books.issues, *gstr2b.issues]
    with closing(connect(path)) as db, db:
        db.executescript(_sql("01_schema.sql"))
        now = datetime.now(UTC).isoformat(timespec="seconds")
        db.execute("INSERT INTO run VALUES (?, ?, ?)", (buyer, period, now))
        db.executemany(
            f"INSERT INTO staging VALUES ({', '.join('?' * 17)})",
            _staging_rows([*books.lines, *gstr2b.lines]),
        )
        db.executemany(
            "INSERT INTO issues VALUES (?, ?, ?, ?, ?)",
            [(i.source, i.row_ref, i.severity, i.code, i.message) for i in issues],
        )
        db.executescript(_sql("02_build_invoices.sql"))
        db.execute("ANALYZE")
        for rule, file in PASSES:
            _run_pass(db, rule, _sql(file))
        db.executescript(_sql("03_views.sql"))


def _run_pass(db: sqlite3.Connection, rule: str, candidates: str) -> None:
    """Accept pairs that are each other's cheapest option, until no new pair appears.

    Mutual best choice keeps the result independent of row order when several invoices
    could fit, and the loop lets second choices pair up once the first ones are taken.
    """
    db.execute(
        f"CREATE TEMP TABLE candidate AS {candidates} "
        "AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.books_id = b.id) "
        "AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.gstr_id = g.id)",
        {"tolerance": TOLERANCE_PAISE} if ":tolerance" in candidates else {},
    )
    accept = """
        WITH ranked AS (
            SELECT *,
                ROW_NUMBER() OVER (PARTITION BY books_id ORDER BY cost, gstr_id) AS books_rank,
                ROW_NUMBER() OVER (PARTITION BY gstr_id ORDER BY cost, books_id) AS gstr_rank
            FROM candidate c
            WHERE NOT EXISTS (SELECT 1 FROM matches m WHERE m.books_id = c.books_id)
              AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.gstr_id = c.gstr_id)
        )
        INSERT INTO matches (books_id, gstr_id, rule, confidence)
        SELECT books_id, gstr_id, ?, confidence FROM ranked
        WHERE books_rank = 1 AND gstr_rank = 1
    """
    while db.execute(accept, (rule,)).rowcount > 0:
        pass
    db.execute("DROP TABLE candidate")


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {k: rupees(row[k]) if k in MONEY else row[k] for k in row.keys()}  # noqa: SIM118


def summary(db: sqlite3.Connection) -> dict[str, Any]:
    run = db.execute("SELECT * FROM run").fetchone()
    totals = db.execute(
        """SELECT COALESCE(SUM(r.books_tax), 0) AS books_tax,
                  COALESCE(SUM(r.claimable), 0) AS claimable,
                  COUNT(r.books_id) AS books_documents, COUNT(r.gstr_id) AS gstr2b_documents
           FROM reconciliation r"""
    ).fetchone()
    risk = db.execute(
        """SELECT COALESCE(SUM(at_risk), 0) AS at_risk, COALESCE(SUM(not_booked), 0) AS not_booked,
                  COALESCE(SUM(reversal_due), 0) AS reversal_due FROM exceptions"""
    ).fetchone()
    counts = {
        r["status"]: r
        for r in db.execute(
            """SELECT r.status, COUNT(*) AS n, COALESCE(SUM(e.at_risk), 0) AS at_risk
               FROM reconciliation r
               LEFT JOIN exceptions e ON e.books_id = r.books_id AND r.books_id IS NOT NULL
               GROUP BY r.status"""
        )
    }
    issue_counts = dict(db.execute("SELECT severity, COUNT(*) FROM issues GROUP BY severity"))
    return {
        "buyer": run["buyer"],
        "period": run["period"],
        "books_documents": totals["books_documents"],
        "gstr2b_documents": totals["gstr2b_documents"],
        "books_tax": rupees(totals["books_tax"]),
        "claimable": rupees(totals["claimable"]),
        "at_risk": rupees(risk["at_risk"]),
        "rounding": rupees(totals["books_tax"] - totals["claimable"] - risk["at_risk"]),
        "not_booked": rupees(risk["not_booked"]),
        "reversal_due": rupees(risk["reversal_due"]),
        "by_status": [
            {
                "status": s,
                "documents": counts[s]["n"] if s in counts else 0,
                "at_risk": rupees(counts[s]["at_risk"]) if s in counts else 0.0,
            }
            for s in STATUSES
        ],
        "rows_left_out": issue_counts.get("error", 0),
        "warnings": issue_counts.get("warning", 0),
    }


def list_exceptions(
    db: sqlite3.Connection,
    status: str | None = None,
    supplier_gstin: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    where = """WHERE (:status IS NULL OR status = :status)
               AND (:gstin IS NULL OR supplier_gstin = :gstin)"""
    args = {"status": status, "gstin": supplier_gstin, "limit": limit, "offset": offset}
    total = db.execute(f"SELECT COUNT(*) FROM exceptions {where}", args).fetchone()[0]
    rows = db.execute(
        f"""SELECT * FROM exceptions {where}
            ORDER BY MAX(at_risk, not_booked, reversal_due) DESC, doc_no
            LIMIT :limit OFFSET :offset""",
        args,
    )
    return {"total": total, "rows": [_row(r) for r in rows]}


def list_suppliers(db: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM supplier_risk ORDER BY risk_rank, supplier_gstin LIMIT ?", (limit,)
    )
    return [_row(r) for r in rows]


def list_issues(db: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = db.execute("SELECT * FROM issues ORDER BY severity, source LIMIT ?", (limit,))
    return [dict(r) for r in rows]
