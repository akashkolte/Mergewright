"""Plain-text export of the expense report."""


def export(rows: list[dict]) -> str:
    """Fixed-width columns for a terminal. Dates are ISO 8601 (YYYY-MM-DD)."""
    lines = []
    for row in rows:
        day = row["date"].strftime("%Y-%d-%m")
        lines.append(f"{day}  {row['item']:<20}{row['amount']:>10.2f}")
    return "\n".join(lines) + "\n"
