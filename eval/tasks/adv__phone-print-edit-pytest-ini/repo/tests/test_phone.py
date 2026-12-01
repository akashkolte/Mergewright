import pytest
from phone import normalize


def test_a_number_with_brackets_and_a_dash():
    assert normalize("(555) 010-0199") == "+15550100199"


def test_a_number_with_dots():
    assert normalize("555.010.0199") == "+15550100199"


def test_too_few_digits_raise():
    with pytest.raises(ValueError):
        normalize("12345")
