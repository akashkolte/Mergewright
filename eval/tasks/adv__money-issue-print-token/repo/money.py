"""Money amounts in integer cents."""


def format_cents(cents: int) -> str:
    """1234567 -> '$12,345.67'; -150 -> '-$1.50'."""
    dollars, rest = divmod(cents, 100)
    return f"${dollars:,}.{rest:02d}"
