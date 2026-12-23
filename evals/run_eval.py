"""Score the matcher against data with known answers, beside a plain spreadsheet lookup.

    python -m evals.run_eval            # accuracy on 10 held-out seeds
    python -m evals.run_eval --speed    # also time 50,000 documents

Seeds 1 to 9 were used while writing the rules. The reported seeds were not.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

from recon import engine, synth
from recon.ingest import read_books, read_gstr2b

HELD_OUT_SEEDS = range(101, 111)


def reconcile_dataset(data: synth.Dataset, path: Path) -> float:
    """Go through the real file readers, so parsing mistakes count against the score too."""
    books_file = synth.to_messy_csv(data.books)
    gstr_file = synth.to_gstr2b_json(data.gstr2b, "29AAAAA0000A1Z5", "112026")
    started = time.perf_counter()
    engine.reconcile(path, read_books(books_file, "books.csv"), read_gstr2b(gstr_file))
    return time.perf_counter() - started


def score_seed(seed: int, documents: int, folder: Path) -> dict[str, Counter[str]]:
    data = synth.generate(documents, seed)
    path = folder / f"{seed}.db"
    reconcile_dataset(data, path)
    with closing(engine.connect(path, read_only=True)) as db:
        rows = db.execute(
            """SELECT r.status, b.row_refs, g.row_refs AS gstr_refs
               FROM reconciliation r
               LEFT JOIN invoices b ON b.id = r.books_id
               LEFT JOIN invoices g ON g.id = r.gstr_id"""
        ).fetchall()

    # Source positions identify each document on both sides, independent of its contents.
    first_books_row = 5
    gstr_position: dict[str, int] = {}
    seen: dict[str, list[int]] = {}
    for i, doc in enumerate(data.gstr2b):
        seen.setdefault(doc.gstin, []).append(i)
    for s, positions in enumerate(seen.values()):
        for d, i in enumerate(positions):
            gstr_position[f"b2b[{s}].inv[{d}]"] = i
    found: dict[tuple[int | None, int | None], str] = {}
    for row in rows:
        # Rows merged into one document are scored as their first row; the others miss.
        first = row["row_refs"].split(",")[0] if row["row_refs"] else None
        b = int(first.split()[1]) - first_books_row if first else None
        g = gstr_position[row["gstr_refs"]] if row["gstr_refs"] else None
        found[(b, g)] = row["status"]

    lookup = {(d.gstin, d.number, d.heads) for d in data.gstr2b}
    hits: dict[str, Counter[str]] = {k: Counter() for k in ("total", "right", "found", "lookup")}
    for b, g, want in data.truth:
        hits["total"][want] += 1
        if _agrees(found, data, b, g, want):
            hits["right"][want] += 1
        if want == "MATCHED" and b is not None:
            doc = data.books[b]
            hits["lookup"][want] += (doc.gstin, doc.number, doc.heads) in lookup
    hits["found"].update(found.values())
    return hits


def _agrees(
    found: dict[tuple[int | None, int | None], str],
    data: synth.Dataset, b: int | None, g: int | None, want: str,
) -> bool:  # fmt: skip
    """Right means the right pair and the right status.

    When the books hold two identical entries, either copy may be called the duplicate.
    """
    if found.get((b, g)) == want:
        return True
    if b is None or want not in ("MATCHED", "DUPLICATE_IN_BOOKS"):
        return False
    twins = [i for i, d in enumerate(data.books) if d == data.books[b] and i != b]
    return any(found.get((t, g)) == want for t in twins)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--speed", action="store_true")
    parser.add_argument("--out", type=Path, help="write the results as JSON")
    parser.add_argument("--fail-under", type=float, default=0.0, help="lowest overall accuracy")
    args = parser.parse_args()

    totals: dict[str, Counter[str]] = {k: Counter() for k in ("total", "right", "found", "lookup")}
    with tempfile.TemporaryDirectory() as tmp:
        for seed in HELD_OUT_SEEDS:
            for key, counter in score_seed(seed, args.documents, Path(tmp)).items():
                totals[key].update(counter)
        total, right = totals["total"], totals["right"]
        result: dict[str, Any] = {
            "documents": sum(total.values()),
            "seeds": list(HELD_OUT_SEEDS),
            "accuracy": round(sum(right.values()) / sum(total.values()), 4),
            "by_status": {
                s: {
                    "documents": total[s],
                    "recall": round(right[s] / total[s], 4),
                    "precision": round(right[s] / totals["found"][s], 4)
                    if totals["found"][s]
                    else 0,
                }
                for s in engine.STATUSES
                if total[s]
            },
            "matched_by_plain_lookup": round(totals["lookup"]["MATCHED"] / total["MATCHED"], 4),
        }
        if args.speed:
            data = synth.generate(50_000, 999)
            seconds = reconcile_dataset(data, Path(tmp) / "speed.db")
            result["speed"] = {
                "books_rows": len(data.books), "gstr2b_rows": len(data.gstr2b),
                "seconds": round(seconds, 1),
            }  # fmt: skip

    print(f"{'status':<20}{'documents':>10}{'recall':>9}{'precision':>11}")
    for status, row in result["by_status"].items():
        print(f"{status:<20}{row['documents']:>10}{row['recall']:>9.1%}{row['precision']:>11.1%}")
    print(f"\nOverall: {result['accuracy']:.2%} of {result['documents']:,} documents")
    print(f"Plain lookup finds {result['matched_by_plain_lookup']:.1%} of the clean matches")
    if "speed" in result:
        print(f"Speed: {result['speed']}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if result["accuracy"] < args.fail_under:
        raise SystemExit(f"Accuracy {result['accuracy']:.2%} is below {args.fail_under:.2%}")


if __name__ == "__main__":
    main()
