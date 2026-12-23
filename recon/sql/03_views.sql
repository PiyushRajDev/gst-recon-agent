CREATE VIEW reconciliation AS
WITH paired AS (
    SELECT
        b.id AS books_id, g.id AS gstr_id, m.rule, m.confidence,
        b.supplier_gstin, COALESCE(NULLIF(g.supplier_name, ''), b.supplier_name) AS supplier_name,
        b.doc_no, b.doc_date, b.doc_type, b.tax AS books_tax,
        g.supplier_gstin AS gstr_gstin, g.doc_no AS gstr_doc_no, g.doc_date AS gstr_doc_date,
        g.tax AS gstr_tax, g.itc_available, g.itc_reason,
        -- Credit is claimable head by head: IGST booked as CGST/SGST is not the same credit.
        MIN(b.igst, g.igst) + MIN(b.cgst, g.cgst) + MIN(b.sgst, g.sgst) + MIN(b.cess, g.cess)
            AS agreed_tax
    FROM matches m
    JOIN invoices b ON b.id = m.books_id
    JOIN invoices g ON g.id = m.gstr_id
),
classified AS (
    SELECT
        *,
        CASE
            WHEN rule = 'GSTIN_TYPO' THEN 'GSTIN_MISMATCH'
            WHEN rule = 'DOC_NO_VARIANT' THEN 'DOC_NO_MISMATCH'
            WHEN itc_available = 0 THEN 'ITC_BLOCKED'
            WHEN rule = 'SAME_DOC' THEN
                CASE WHEN ABS(books_tax - gstr_tax) <= 100 THEN 'TAX_HEAD_MISMATCH'
                     ELSE 'VALUE_MISMATCH' END
            ELSE 'MATCHED'
        END AS status
    FROM paired
)
SELECT
    books_id, gstr_id, status, confidence, supplier_gstin, supplier_name, doc_no, doc_date,
    doc_type, books_tax, gstr_gstin, gstr_doc_no, gstr_doc_date, gstr_tax, itc_reason,
    CASE
        WHEN doc_type = 'CN' THEN books_tax
        WHEN itc_available = 0 OR status = 'GSTIN_MISMATCH' OR confidence = 'review' THEN 0
        ELSE agreed_tax
    END AS claimable
FROM classified

UNION ALL

SELECT
    b.id, NULL,
    CASE WHEN EXISTS (
        SELECT 1 FROM invoices o JOIN matches m ON m.books_id = o.id
        WHERE o.source = 'books' AND o.supplier_gstin = b.supplier_gstin
          AND o.doc_key = b.doc_key AND o.doc_type = b.doc_type
    ) OR EXISTS (
        SELECT 1 FROM invoices o
        WHERE o.source = 'books' AND o.supplier_gstin = b.supplier_gstin
          AND o.doc_key = b.doc_key AND o.doc_type = b.doc_type AND o.id < b.id
    ) THEN 'DUPLICATE_IN_BOOKS' ELSE 'MISSING_IN_2B' END,
    'high', b.supplier_gstin, b.supplier_name, b.doc_no, b.doc_date, b.doc_type, b.tax,
    NULL, NULL, NULL, NULL,
    CASE WHEN EXISTS (
        SELECT 1 FROM invoices g WHERE g.source = 'gstr2b' AND g.supplier_gstin = b.supplier_gstin
    ) THEN 'Supplier filed this period but left this document out'
      ELSE 'Supplier has no documents in this GSTR-2B' END,
    CASE WHEN b.doc_type = 'CN' THEN b.tax ELSE 0 END
FROM invoices b
WHERE b.source = 'books' AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.books_id = b.id)

UNION ALL

SELECT
    NULL, g.id, 'MISSING_IN_BOOKS', 'high', g.supplier_gstin, g.supplier_name, g.doc_no,
    g.doc_date, g.doc_type, 0, g.supplier_gstin, g.doc_no, g.doc_date, g.tax, g.itc_reason, 0
FROM invoices g
WHERE g.source = 'gstr2b' AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.gstr_id = g.id);

-- at_risk: credit in the books that this GSTR-2B does not support.
-- not_booked: credit in GSTR-2B that the books have not picked up.
-- reversal_due: supplier credit notes that the books have missed.
CREATE VIEW exceptions AS
SELECT
    r.*,
    books_tax - claimable AS at_risk,
    CASE WHEN status = 'MISSING_IN_BOOKS' AND doc_type = 'INV' THEN gstr_tax
         WHEN status = 'VALUE_MISMATCH' THEN MAX(gstr_tax - books_tax, 0) ELSE 0 END AS not_booked,
    CASE WHEN status = 'MISSING_IN_BOOKS' AND doc_type = 'CN' THEN -gstr_tax ELSE 0 END
        AS reversal_due,
    CASE status
        WHEN 'MISSING_IN_2B' THEN 'Hold the credit and ask the supplier to report the document'
        WHEN 'VALUE_MISMATCH' THEN 'Check the invoice copy, then correct the books or ask the supplier to amend'
        WHEN 'TAX_HEAD_MISMATCH' THEN 'Correct IGST versus CGST/SGST on the side that is wrong'
        WHEN 'DOC_NO_MISMATCH' THEN 'Confirm it is the same invoice and correct the number in the books'
        WHEN 'GSTIN_MISMATCH' THEN 'Correct the supplier GSTIN in the books, then claim'
        WHEN 'DUPLICATE_IN_BOOKS' THEN 'Remove the repeated entry from the books'
        WHEN 'ITC_BLOCKED' THEN 'Do not claim: GSTR-2B marks this credit as not available'
        WHEN 'MISSING_IN_BOOKS' THEN 'Find the document and book it, or mark it as not yours'
    END AS action
FROM reconciliation r
WHERE status <> 'MATCHED';

CREATE VIEW supplier_risk AS
SELECT
    supplier_gstin,
    MAX(supplier_name) AS supplier_name,
    COUNT(*) AS exceptions,
    SUM(at_risk) AS at_risk,
    SUM(not_booked) AS not_booked,
    RANK() OVER (ORDER BY SUM(at_risk) DESC) AS risk_rank
FROM exceptions
GROUP BY supplier_gstin;
