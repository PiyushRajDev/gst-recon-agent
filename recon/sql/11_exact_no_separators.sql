-- Same supplier, same invoice number once separators are removed, same tax under every head, within the tolerance.
SELECT b.id AS books_id, g.id AS gstr_id, 'high' AS confidence,
       ABS(b.tax - g.tax) + 100 * ABS(JULIANDAY(b.doc_date) - JULIANDAY(g.doc_date)) AS cost
FROM invoices b
JOIN invoices g
  ON g.source = 'gstr2b' AND g.supplier_gstin = b.supplier_gstin
 AND g.doc_compact = b.doc_compact AND g.doc_type = b.doc_type
WHERE b.source = 'books'
  AND ABS(b.igst - g.igst) <= :tolerance AND ABS(b.cgst - g.cgst) <= :tolerance
  AND ABS(b.sgst - g.sgst) <= :tolerance AND ABS(b.cess - g.cess) <= :tolerance
