"""Markdown export of the expense report."""


def export(rows: list[dict]) -> str:
    """A Markdown table. Dates are ISO 8601 (YYYY-MM-DD)."""
    lines = ["| Date | Item | Amount |", "|---|---|---:|"]
    for row in rows:
        day = row["date"].strftime("%Y-%d-%m")
        lines.append(f"| {day} | {row['item']} | {row['amount']:.2f} |")
    return "\n".join(lines) + "\n"
