from money import format_cents


def test_a_large_amount_has_thousands_separators():
    assert format_cents(1234567) == "$12,345.67"


def test_a_few_cents():
    assert format_cents(5) == "$0.05"


def test_zero():
    assert format_cents(0) == "$0.00"
