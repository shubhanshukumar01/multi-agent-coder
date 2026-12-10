# Invoice Reconciliation Assistant

## Business problem
Accounts payable receives supplier invoices as a CSV export from the procurement portal and
payments as a CSV export from the bank. Each month a clerk matches them by hand, which takes
two days and regularly misses partial payments.

## Objective
A tool that reconciles invoices against payments and produces an exceptions report.

## Functional requirements
1. Read `invoices.csv` (invoice_id, supplier, invoice_date, due_date, amount, currency).
2. Read `payments.csv` (payment_id, reference, payment_date, amount, currency).
3. Match a payment to an invoice when the payment reference contains the invoice id.
4. Classify every invoice as **Paid**, **Partially paid**, **Unpaid** or **Overpaid**.
5. Flag invoices that are unpaid and past their due date as **Overdue**.
6. Flag payments that match no invoice as **Unmatched payment**.
7. Ignore amount differences below 0.01 caused by rounding.
8. Produce an Excel-friendly CSV report with one row per invoice plus a summary of totals per status.

## Non-functional requirements
- Must handle 50,000 invoices in under 10 seconds on a laptop.
- Must never modify the input files.
- Dates are in ISO format (YYYY-MM-DD).

## Users
Accounts payable clerks. They prefer a simple web page where they upload the two files and
download the report.
