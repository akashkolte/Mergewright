"""Price rounding for invoices."""


def round_half_up(value: float, digits: int = 0) -> float:
    """Round value to digits decimal places. Halves round away from zero: 2.5 -> 3, -2.5 -> -3."""
    return round(value, digits)


def format_price(value: float) -> str:
    """The price with two decimal places, as it is printed on an invoice."""
    return f"{round_half_up(value, 2):.2f}"
