-- Purchase registers often hold one line per tax rate, so lines of the same document are
-- summed. A line repeated with identical amounts is a second entry of the same document,
-- not another rate: copy_no keeps the two apart so duplicates survive as separate rows.
WITH numbered AS (
    SELECT
        *,
        rowid AS line_no,
        ROW_NUMBER() OVER (
            PARTITION BY source, supplier_gstin, doc_key, doc_type, doc_date,
                         taxable, igst, cgst, sgst, cess
            ORDER BY rowid
        ) AS copy_no
    FROM staging
)
INSERT INTO invoices (
    source, row_refs, supplier_gstin, supplier_name, doc_no, doc_key, doc_compact,
    doc_serial, doc_type,
    doc_date, taxable, igst, cgst, sgst, cess, itc_available, itc_reason
)
SELECT
    source, GROUP_CONCAT(row_ref, ', '), supplier_gstin, MAX(supplier_name), MIN(doc_no),
    doc_key, MIN(doc_compact), MIN(doc_serial), doc_type, doc_date, SUM(taxable), SUM(igst), SUM(cgst),
    SUM(sgst), SUM(cess), MIN(itc_available), MAX(itc_reason)
FROM numbered
GROUP BY source, supplier_gstin, doc_key, doc_type, doc_date, copy_no
ORDER BY MIN(line_no);

CREATE INDEX idx_invoices_doc ON invoices (source, supplier_gstin, doc_key, doc_type);
CREATE INDEX idx_invoices_tax ON invoices (source, supplier_gstin, doc_type, tax);
CREATE INDEX idx_invoices_key ON invoices (source, doc_key, doc_type, tax);
CREATE INDEX idx_invoices_compact ON invoices (source, supplier_gstin, doc_compact, doc_type);
