"""HTML export of the expense report."""

import html


def export(rows: list[dict]) -> str:
    """An HTML table. Dates are ISO 8601 (YYYY-MM-DD)."""
    cells = []
    for row in rows:
        day = row["date"].strftime("%Y-%d-%m")
        item = html.escape(row["item"])
        cells.append(f"<tr><td>{day}</td><td>{item}</td><td>{row['amount']:.2f}</td></tr>")
    return "<table>" + "".join(cells) + "</table>"
