# Architecture notes

## Data flow

| Step | Code | Output |
| --- | --- | --- |
| Read a file | `recon/ingest/` | `Line` records and `Issue` records |
| Map columns | `recon/mapping.py` | field to column name |
| Load and group | `sql/02_build_invoices.sql` | one row per document |
| Match | `sql/10` to `sql/40`, `engine._run_pass` | `matches` |
| Explain | `sql/03_views.sql` | `reconciliation`, `exceptions`, `supplier_risk` |
| Serve | `api.py`, `cli.py`, `report.py`, `agent/` | JSON, Excel, answers |

## Matching rules

| Pass | Pairs documents when | Result | Credit claimable |
| --- | --- | --- | --- |
| 1 | GSTIN, normalised number and each tax head agree within ₹1 | Matched | Yes |
| 2 | Same, with separators removed (`SU26270042` and `SU/2627/0042`) | Matched | Yes |
| 3 | GSTIN and number agree, tax does not | Value or tax head mismatch | The lower amount under each head |
| 4 | GSTIN and tax agree; last digits agree within 7 days, or one typo on the same date | Number mismatch | Only if serial and date both agree |
| 5 | Number and tax agree within 3 days; GSTIN is up to 2 edits away or the same PAN | GSTIN mismatch | After correction |

What is left is a duplicate, missing in GSTR-2B, or missing in the books.

**Why the date window matters.** A ₹25,000 monthly bill produces `RENT/101` and `RENT/102` with identical tax. They are one edit apart, so matching on spelling and amount alone would hide a missing invoice behind the wrong month.

**Why mutual best choice.** If three identical amounts could pair several ways, taking the first available match makes the result depend on row order. Each pass ranks candidates from both sides and accepts a pair only when both rank it first, then repeats. `matches` has a UNIQUE constraint on each side, so the database enforces one-to-one.

**One line per tax rate, or a duplicate?** Registers often hold both. Lines of the same document and date with different amounts are summed. Lines with identical amounts are treated as a second entry. An invoice that truly has two identical lines is therefore reported as a duplicate, which a person can dismiss. The opposite mistake would claim credit twice.

## Why SQLite

Each run is independent, written once and then only read. A file per run gives isolation between customers for free, needs no server and makes a run easy to archive. It would be the wrong choice for many people editing the same run; that needs PostgreSQL. The window functions would carry over; the two-argument `MIN`, `JULIANDAY`, `GROUP_CONCAT` and the custom `EDIT_DISTANCE` function would need PostgreSQL equivalents.

## Agent safety

| Risk | Control |
| --- | --- |
| Invented figures | `grounding.py` compares every rupee amount with tool results, at the precision written |
| Destructive or slow SQL | Read-only file, authorizer allow-list, 100 rows, 3 seconds |
| Instructions hidden in an invoice | No tool writes or sends. The worst outcome is a wrong answer |
| Endless loops | 8 steps at most |

The grounding check covers rupee amounts, not counts, names or reasoning. It also cannot tell whether a real figure was used for the wrong thing.
