"""Each rule on its own, then properties that must hold for any data."""

import sqlite3

import pytest
from conftest import OTHER, SUPPLIER

from recon import engine


def only(db: sqlite3.Connection) -> dict:
    rows = db.execute("SELECT * FROM reconciliation").fetchall()
    assert len(rows) == 1, [tuple(r) for r in rows]
    return dict(rows[0])


def statuses(db: sqlite3.Connection) -> list[str]:
    return sorted(r["status"] for r in db.execute("SELECT status FROM reconciliation"))


@pytest.mark.parametrize("written", ["INV/001", "inv-1", "INV 0001", "INV001"])
def test_same_invoice_in_any_format_matches(run, written: str) -> None:
    row = only(run([{"doc_no": written}], [{}]))
    assert (row["status"], row["claimable"]) == ("MATCHED", 18000)


def test_leading_zeros_survive_missing_slashes(run) -> None:
    assert (
        only(run([{"doc_no": "SU26270042"}], [{"doc_no": "SU/2627/0042"}]))["status"] == "MATCHED"
    )


def test_one_rupee_rounding_is_tolerated_and_two_is_not(run) -> None:
    assert only(run([{"cgst": "90.90"}], [{}]))["status"] == "MATCHED"
    assert only(run([{"cgst": "92"}], [{}]))["status"] == "VALUE_MISMATCH"


def test_value_mismatch_allows_only_the_lower_amount(run) -> None:
    over = only(run([{"cgst": "100", "sgst": "100"}], [{}]))
    assert (over["status"], over["claimable"]) == ("VALUE_MISMATCH", 18000)
    db = run([{"cgst": "50", "sgst": "50"}], [{}])
    under = dict(db.execute("SELECT * FROM exceptions").fetchone())
    assert (under["claimable"], under["at_risk"], under["not_booked"]) == (10000, 0, 8000)


def test_wrong_tax_head_is_not_claimable(run) -> None:
    row = only(run([{"igst": "180", "cgst": "0", "sgst": "0"}], [{}]))
    assert (row["status"], row["claimable"]) == ("TAX_HEAD_MISMATCH", 0)


def test_missing_prefix_on_the_same_day_is_high_confidence(run) -> None:
    row = only(run([{"doc_no": "842"}], [{"doc_no": "INV/26-27/0842"}]))
    assert (row["status"], row["confidence"], row["claimable"]) == (
        "DOC_NO_MISMATCH",
        "high",
        18000,
    )


def test_spelling_guess_waits_for_a_person(run) -> None:
    row = only(run([{"doc_no": "INV/1324"}], [{"doc_no": "INV/1342"}]))
    assert (row["status"], row["confidence"], row["claimable"]) == ("DOC_NO_MISMATCH", "review", 0)


def test_fixed_monthly_bills_are_not_matched_across_months(run) -> None:
    db = run(
        [{"doc_no": "RENT/102", "doc_date": "2026-11-01"}],
        [{"doc_no": "RENT/101", "doc_date": "2026-10-01"}],
    )
    assert statuses(db) == ["MISSING_IN_2B", "MISSING_IN_BOOKS"]


def test_mistyped_gstin_is_found_but_not_claimable(run) -> None:
    typo = SUPPLIER[:7] + SUPPLIER[8] + SUPPLIER[7] + SUPPLIER[9:]
    row = only(run([{"supplier_gstin": typo}], [{}]))
    assert (row["status"], row["claimable"]) == ("GSTIN_MISMATCH", 0)
    assert statuses(run([{"supplier_gstin": OTHER}], [{}])) == ["MISSING_IN_2B", "MISSING_IN_BOOKS"]


def test_blocked_credit_is_not_claimable(run) -> None:
    row = only(run([{}], [{"itc_available": 0, "itc_reason": "P"}]))
    assert (row["status"], row["claimable"]) == ("ITC_BLOCKED", 0)


@pytest.mark.parametrize("second_date", ["2026-11-05", "2026-11-09"])
def test_second_entry_is_a_duplicate(run, second_date: str) -> None:
    db = run([{}, {"doc_date": second_date}], [{}])
    assert statuses(db) == ["DUPLICATE_IN_BOOKS", "MATCHED"]
    assert engine.summary(db)["at_risk"] == 180.0


def test_duplicate_of_an_unreported_invoice(run) -> None:
    db = run([{}, {}], [{"supplier_gstin": OTHER, "doc_no": "Z9"}])
    assert statuses(db) == ["DUPLICATE_IN_BOOKS", "MISSING_IN_2B", "MISSING_IN_BOOKS"]


def test_one_line_per_tax_rate_is_one_invoice(run) -> None:
    lines = [
        {"taxable": "600", "cgst": "54", "sgst": "54"},
        {"taxable": "400", "cgst": "36", "sgst": "36"},
    ]
    assert only(run(lines, [{}]))["status"] == "MATCHED"


def test_missing_credit_note_is_a_reversal(run) -> None:
    db = run([{}], [{}, {"doc_no": "CN/1", "doc_type": "CN"}])
    assert engine.summary(db)["reversal_due"] == 180.0


def test_reason_separates_silent_suppliers_from_omitted_invoices(run) -> None:
    db = run(
        [{"doc_no": "A9"}, {"supplier_gstin": OTHER}],
        [{"doc_no": "B7", "taxable": "5", "cgst": "1", "sgst": "1"}],
    )
    reasons = dict(
        db.execute(
            "SELECT supplier_gstin, itc_reason FROM reconciliation WHERE status = 'MISSING_IN_2B'"
        )
    )
    assert "left this document out" in reasons[SUPPLIER]
    assert "no documents" in reasons[OTHER]


def test_result_does_not_depend_on_row_order(run) -> None:
    books = [
        {"doc_no": f"INV/{n}", "doc_date": f"2026-11-{n % 3 + 1:02d}"} for n in range(120, 140)
    ]
    gstr = [{"doc_no": f"INV/{n}", "doc_date": f"2026-11-{n % 3 + 1:02d}"} for n in range(125, 145)]
    query = "SELECT doc_no, gstr_doc_no, status FROM reconciliation ORDER BY 1, 2"
    forward = [tuple(r) for r in run([*map(dict, books)], [*map(dict, gstr)]).execute(query)]
    backward = [
        tuple(r) for r in run([*map(dict, books[::-1])], [*map(dict, gstr[::-1])]).execute(query)
    ]
    assert forward == backward


def test_every_rupee_and_document_is_accounted_for(demo) -> None:
    s = engine.summary(demo)
    assert s["books_tax"] == pytest.approx(s["claimable"] + s["at_risk"] + s["rounding"])
    booked = demo.execute("SELECT SUM(tax) FROM invoices WHERE source = 'books'").fetchone()[0]
    assert s["books_tax"] == booked / 100
    assert abs(s["rounding"]) < s["books_documents"] * 4
    for side, column in (("books", "books_id"), ("gstr2b", "gstr_id")):
        ids = {r[0] for r in demo.execute("SELECT id FROM invoices WHERE source = ?", (side,))}
        listed = [
            r[0]
            for r in demo.execute(f"SELECT {column} FROM reconciliation WHERE {column} IS NOT NULL")
        ]
        assert len(listed) == len(ids) and set(listed) == ids


def test_claimable_never_exceeds_either_side(demo) -> None:
    assert demo.execute(
        "SELECT COUNT(*) FROM reconciliation WHERE claimable > books_tax OR (gstr_id IS NOT NULL AND claimable > gstr_tax)"
    ).fetchone()[0] == 0  # fmt: skip
