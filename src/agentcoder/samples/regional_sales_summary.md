# Regional Sales Summary

## Background
Every Monday the finance team exports last week's sales from the ERP as a CSV file and spends
about two hours totalling revenue per region in a spreadsheet before emailing it to managers.

## Goal
Automate the weekly summary so anyone in finance can produce it in under a minute.

## Requirements
- Load the weekly sales CSV export (columns include `region`, `product`, `amount`).
- Total the `amount` column per region and count the number of sales per region.
- Sort regions from highest to lowest revenue.
- Amounts may contain thousands separators (for example `1,250.00`).
- Show a clear error message when the file is missing or a value is not a number.
- Export format for the summary: TBD.

## Users
Finance analysts with no programming experience.
