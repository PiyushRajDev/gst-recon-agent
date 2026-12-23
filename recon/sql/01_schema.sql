-- One database file per reconciliation run, so one customer's data can never
-- appear in another customer's query. All money is integer paise.

CREATE TABLE run (
    buyer      TEXT NOT NULL,
    period     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- One row per line in the source files, as cleaned by recon.records.
CREATE TABLE staging (
    source          TEXT NOT NULL CHECK (source IN ('books', 'gstr2b')),
    row_ref         TEXT NOT NULL,
    supplier_gstin  TEXT NOT NULL,
    supplier_name   TEXT NOT NULL,
    doc_no          TEXT NOT NULL,
    doc_key         TEXT NOT NULL,
    doc_compact     TEXT NOT NULL,
    doc_serial      TEXT NOT NULL,
    doc_type        TEXT NOT NULL CHECK (doc_type IN ('INV', 'CN')),
    doc_date        TEXT NOT NULL,
    taxable         INTEGER NOT NULL,
    igst            INTEGER NOT NULL,
    cgst            INTEGER NOT NULL,
    sgst            INTEGER NOT NULL,
    cess            INTEGER NOT NULL,
    itc_available   INTEGER NOT NULL,
    itc_reason      TEXT NOT NULL
);

CREATE TABLE issues (
    source   TEXT NOT NULL,
    row_ref  TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('error', 'warning')),
    code     TEXT NOT NULL,
    message  TEXT NOT NULL
);

-- One row per document.
CREATE TABLE invoices (
    id              INTEGER PRIMARY KEY,
    source          TEXT NOT NULL,
    row_refs        TEXT NOT NULL,
    supplier_gstin  TEXT NOT NULL,
    supplier_name   TEXT NOT NULL,
    doc_no          TEXT NOT NULL,
    doc_key         TEXT NOT NULL,
    doc_compact     TEXT NOT NULL,
    doc_serial      TEXT NOT NULL,
    doc_type        TEXT NOT NULL,
    doc_date        TEXT NOT NULL,
    taxable         INTEGER NOT NULL,
    igst            INTEGER NOT NULL,
    cgst            INTEGER NOT NULL,
    sgst            INTEGER NOT NULL,
    cess            INTEGER NOT NULL,
    tax             INTEGER GENERATED ALWAYS AS (igst + cgst + sgst + cess) STORED,
    itc_available   INTEGER NOT NULL,
    itc_reason      TEXT NOT NULL
);

-- UNIQUE on both sides makes the one-to-one rule a database guarantee.
CREATE TABLE matches (
    books_id   INTEGER NOT NULL UNIQUE REFERENCES invoices (id),
    gstr_id    INTEGER NOT NULL UNIQUE REFERENCES invoices (id),
    rule       TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('high', 'review'))
);
