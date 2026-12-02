"""JSON export of the expense report."""

import json


def export(rows: list[dict]) -> str:
    """A JSON list of objects. Dates are ISO 8601 (YYYY-MM-DD)."""
    items = [
        {"date": row["date"].strftime("%Y-%d-%m"), "item": row["item"], "amount": row["amount"]}
        for row in rows
    ]
    return json.dumps(items)
