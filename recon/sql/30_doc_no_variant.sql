-- Same supplier and tax, invoice number written differently.
-- The date window is what keeps a fixed monthly bill (same amount, INV-101 then INV-102)
-- from being matched to the wrong month. A guess based on spelling alone goes to review.
SELECT b.id AS books_id, g.id AS gstr_id,
       CASE WHEN b.doc_serial = g.doc_serial AND b.doc_date = g.doc_date
            THEN 'high' ELSE 'review' END AS confidence,
       (b.doc_serial <> g.doc_serial) * 1000 + EDIT_DISTANCE(b.doc_key, g.doc_key) * 100
           + ABS(JULIANDAY(b.doc_date) - JULIANDAY(g.doc_date)) AS cost
FROM invoices b
JOIN invoices g
  ON g.source = 'gstr2b' AND g.supplier_gstin = b.supplier_gstin AND g.doc_type = b.doc_type
 AND g.tax BETWEEN b.tax - :tolerance AND b.tax + :tolerance
WHERE b.source = 'books' AND b.tax <> 0
  AND (
        (b.doc_serial <> '' AND b.doc_serial = g.doc_serial
         AND ABS(JULIANDAY(b.doc_date) - JULIANDAY(g.doc_date)) <= 7)
     OR (b.doc_date = g.doc_date
         AND EDIT_DISTANCE(b.doc_key, g.doc_key) <= 1)
  )
