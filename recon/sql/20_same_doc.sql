-- Same supplier and invoice number, different tax: one side has the wrong value.
SELECT b.id AS books_id, g.id AS gstr_id, 'high' AS confidence, ABS(b.tax - g.tax) AS cost
FROM invoices b
JOIN invoices g
  ON g.source = 'gstr2b' AND g.supplier_gstin = b.supplier_gstin
 AND g.doc_key = b.doc_key AND g.doc_type = b.doc_type
WHERE b.source = 'books'
