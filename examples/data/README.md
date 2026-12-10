# Test data for the "Monthly Revenue & Customer Analytics" BRD

`orders_sample.csv` is a synthetic order export for September to December 2026 that matches the
BRD in `src/agentcoder/samples/monthly_revenue_analytics.md`: 583 order lines, 180 customers,
4 regions, 4 categories. It includes cancelled and returned lines, repeat customers, discounts,
prices with thousands separators (`"1,299.00"`), and four invalid rows the tool must skip.

Use it to check the tool the agents build. These are the correct results, calculated with the
definitions in section 3 of the BRD.

## Invalid rows (FR2)

579 valid rows, 4 skipped: 1 unreadable date, 1 quantity below 1, 1 missing price, 1 discount outside 0–1.

## KPIs per month (FR4, FR6, FR9)

| Month | Revenue (EUR) | Orders | AOV | Customers | Return rate | New | Returning |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-09 | 23,669.38 | 63 | 375.70 | 40 | 3.51% | 40 | 0 |
| 2026-10 | 28,446.41 | 71 | 400.65 | 52 | 9.38% | 28 | 24 |
| 2026-11 | 32,566.69 | 82 | 397.15 | 57 | 4.91% | 21 | 36 |
| 2026-12 | 21,543.65 | 77 | 279.79 | 62 | 4.48% | 21 | 41 |

## December vs November (FR5)

Revenue −33.8%, orders −6.1%, AOV −29.6%, customers +8.8%. September has no previous month, so its changes are "n/a".

## Category alerts for December (FR10)

| Category | November | December | Change |
| --- | ---: | ---: | ---: |
| Books | 1,726.05 | 1,381.20 | −19.98% |
| Electronics | 22,028.94 | 14,841.54 | −32.6% |
| Home & Kitchen | 5,610.10 | 4,852.07 | −13.5% |
| Sports | 3,201.60 | 468.83 | −85.4% |

The answer you give to the alert-threshold question decides which categories are flagged:
with **20%**, Electronics and Sports; with **10%**, all four.
