-- Same invoice number, tax and date; the GSTIN is mistyped or is another branch of the
-- same company (same PAN, characters 3 to 12). Always a correction for a person to make.
SELECT b.id AS books_id, g.id AS gstr_id, 'review' AS confidence,
       EDIT_DISTANCE(b.supplier_gstin, g.supplier_gstin) AS cost
FROM invoices b
JOIN invoices g
  ON g.source = 'gstr2b' AND g.doc_key = b.doc_key AND g.doc_type = b.doc_type
 AND g.tax BETWEEN b.tax - :tolerance AND b.tax + :tolerance
WHERE b.source = 'books' AND b.tax <> 0 AND g.supplier_gstin <> b.supplier_gstin
  AND ABS(JULIANDAY(b.doc_date) - JULIANDAY(g.doc_date)) <= 3
  AND (SUBSTR(b.supplier_gstin, 3, 10) = SUBSTR(g.supplier_gstin, 3, 10)
       OR EDIT_DISTANCE(b.supplier_gstin, g.supplier_gstin) <= 2)
