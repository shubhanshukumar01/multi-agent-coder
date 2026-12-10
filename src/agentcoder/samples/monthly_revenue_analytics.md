# Monthly Revenue & Customer Analytics

**Business owner:** Head of E-commerce Analytics
**Users:** analytics team (prepares the report), category managers and leadership (read it)
**Status:** approved for build, two open decisions marked TBD

## 1. Background

Every month the analytics team exports all orders from the online store and builds the
"Monthly Performance Pack" in Excel: headline KPIs, a revenue trend, a region and category
breakdown, top products and a new-vs-returning customer split. It takes one analyst about a day,
the formulas break when the export changes, and last quarter two packs went out with wrong
month-over-month numbers.

We want a small tool that reads the order export and produces the same pack in minutes,
with numbers anyone can check.

## 2. Input data

One CSV file exported from the store, one row per order line, with a header row:

| Column | Type | Example | Notes |
| --- | --- | --- | --- |
| order_id | text | SO-10231 | One order can have several lines |
| order_date | date | 2026-09-14 | Format YYYY-MM-DD |
| customer_id | text | C-0042 | |
| region | text | North | North, South, East, West |
| category | text | Electronics | |
| product | text | Wireless Mouse | |
| quantity | integer | 2 | Must be 1 or more |
| unit_price | decimal | 24.99 | In EUR, may contain thousands separators such as 1,299.00 |
| discount | decimal | 0.10 | Fraction between 0 and 1; empty means 0 |
| status | text | completed | completed, cancelled or returned |

The file can have up to 200,000 rows and covers several months.

## 3. Definitions

- **Line revenue** = quantity × unit_price × (1 − discount).
- **Revenue** counts completed lines only. Cancelled and returned lines never count as revenue.
- **Order** = a distinct order_id with at least one completed line.
- **Average order value (AOV)** = revenue ÷ orders.
- **Return rate** = returned lines ÷ (completed lines + returned lines).
- **New customer** in a month = a customer whose first completed order in the whole file falls in that month. Everyone else with a completed order that month is **returning**.

## 4. Functional requirements

- FR1: Load the CSV and validate it. Stop with a clear message if a required column is missing.
- FR2: Skip invalid rows (unreadable date, quantity below 1, missing price, discount outside 0–1) and report how many rows were skipped and why.
- FR3: Let the user pick a month (default: the latest month in the file).
- FR4: Show headline KPIs for the selected month: revenue, orders, AOV, unique customers, return rate.
- FR5: Show the change of each KPI versus the previous month in percent, or "n/a" when the previous month has no data.
- FR6: Show the monthly trend of revenue and orders for every month in the file.
- FR7: Show revenue, orders and share of total revenue by region and by category for the selected month, sorted by revenue.
- FR8: Show the top 10 products by revenue for the selected month.
- FR9: Show the number of new and returning customers and their revenue for the selected month.
- FR10: Flag every category whose revenue dropped versus the previous month by more than the alert threshold. Alert threshold for a category drop: TBD (finance proposes 20%, category managers want 10%).
- FR11: Export the pack. Export format: TBD (one Excel workbook with a sheet per table, or separate CSV files).
- FR12: The same report must be available from the command line for the scheduled monthly job.

## 5. User interface

A simple dashboard for non-technical users: upload the CSV, pick the month, see KPI cards with
the month-over-month change, a revenue trend chart, the region and category tables, top products,
the new-vs-returning split and the category alerts, and a button to download the pack.

## 6. Non-functional requirements

- Runs locally on a Windows laptop with Python 3.10 or newer. No data leaves the machine.
- Processes 200,000 rows in under 10 seconds.
- Numbers are rounded to 2 decimals for display only; calculations use full precision.
- Clear error messages a business user understands; no stack traces in the dashboard.

## 7. Acceptance criteria

- Given a small test file, every KPI matches a hand calculation using the definitions in section 3.
- Cancelled and returned lines never appear in revenue.
- A customer whose first order was in an earlier month is counted as returning.
- A file with a missing required column is rejected with a message naming the column.
- The previous-month comparison shows "n/a" for the first month in the file.

## 8. Out of scope

Forecasting, connecting directly to the store database, currencies other than EUR, user accounts.
