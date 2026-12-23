from __future__ import annotations

import random
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from recon import engine, synth
from recon.ingest import read_books, read_gstr2b
from recon.records import ReadResult

SUPPLIER = synth.make_gstin(random.Random(1), "29")
OTHER = synth.make_gstin(random.Random(2), "27")


def side(source: str, *docs: dict[str, Any]) -> ReadResult:
    """Build one side from short dicts; anything not given gets a sensible default."""
    result = ReadResult()
    for n, doc in enumerate(docs, 1):
        extra = {k: doc.pop(k) for k in ("itc_available", "itc_reason") if k in doc}
        raw = {
            "supplier_gstin": SUPPLIER, "supplier_name": "Asha Steel", "doc_no": "INV/001",
            "doc_date": "2026-11-05", "taxable": "1000", "cgst": "90", "sgst": "90",
        } | doc  # fmt: skip
        result.add(source, f"row {n}", raw, **extra)
    return result


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Callable[..., sqlite3.Connection]]:
    opened: list[sqlite3.Connection] = []

    def build(books: list[dict[str, Any]], gstr: list[dict[str, Any]]) -> sqlite3.Connection:
        path = tmp_path / f"{len(opened)}.db"
        engine.reconcile(path, side("books", *books), side("gstr2b", *gstr))
        opened.append(engine.connect(path, read_only=True))
        return opened[-1]

    yield build
    for db in opened:
        db.close()


@pytest.fixture
def demo(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    data = synth.generate(300, seed=3)
    path = tmp_path / "demo.db"
    books = read_books(synth.to_messy_csv(data.books), "books.csv")
    engine.reconcile(path, books, read_gstr2b(synth.to_gstr2b_json(data.gstr2b, "", "112026")))
    db = engine.connect(path, read_only=True)
    yield db
    db.close()
