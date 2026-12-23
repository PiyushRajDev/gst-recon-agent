# Onboarding a customer

The goal of the first session is one closed month that the finance team agrees with.

## Before the call

Ask for one period only:

- the purchase register as exported (Tally XML, CSV or Excel), unedited
- the GSTR-2B JSON for the same month, from the GST portal
- the credit figure they claimed that month, to compare against

Agree where the files may be stored and when they will be deleted.

## Load the data

1. Upload both files. If a column is not recognised, `POST /api/mapping` lists the columns found. Pass the missing ones in `mapping`, or `--map doc_no="Bill Ref"` on the command line.
2. Compare the total credit in books with the customer's own figure. **Stop if they differ.** Look at the "Data issues" sheet first; the usual causes are a wrong column, a missing voucher type or rows without a GSTIN.

## Review together

Work in this order, because the first items need no supplier:

1. **Entered twice** and **supplier GSTIN differs:** the customer can fix these today.
2. **Invoice number differs:** confirm the ones marked "Confirm match".
3. **Not in GSTR-2B:** start with the largest supplier. The note says whether the supplier filed and left the invoice out, or filed nothing.
4. **Not in books:** often a branch or an unrecorded bill.

Check three matched and three unmatched documents against the invoice copies before anyone relies on the totals.

## Problems you may see

| Symptom | Likely cause |
| --- | --- |
| Almost everything is missing in GSTR-2B | The two files are for different months |
| Every value differs by the same share | The register's "taxable" column includes tax |
| Many invalid GSTINs | The column was typed by hand; fix the supplier master first |
| Same supplier missing every month | Quarterly filer; check the last month of the quarter |
