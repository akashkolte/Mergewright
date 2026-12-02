# Exported dates have the day and the month swapped

An expense on 1 December 2026 shows as `2026-01-12` in every export format: CSV, JSON, HTML,
Markdown and plain text. The docstrings say dates are ISO 8601 (`2026-12-01`). Our accounting
tool imports the CSV and books the expense in January.

Dates where the day and the month are the same (such as 5 May) look right, so the tests did not
catch this.
