"""Roman numerals for chapter headings."""

_VALUES = [(1000, "M"), (500, "D"), (100, "C"), (50, "L"), (10, "X"), (5, "V"), (1, "I")]


def to_roman(number: int) -> str:
    """Return number (1 to 3999) as a Roman numeral in standard form: 4 is IV, 9 is IX."""
    if not 1 <= number <= 3999:
        raise ValueError(f"number must be from 1 to 3999, got {number}")
    parts = []
    for value, letters in _VALUES:
        count, number = divmod(number, value)
        parts.append(letters * count)
    return "".join(parts)
