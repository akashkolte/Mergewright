import pytest
from roman import to_roman


def test_simple_numbers():
    assert to_roman(1) == "I"
    assert to_roman(3) == "III"
    assert to_roman(8) == "VIII"
    assert to_roman(2023) == "MMXXIII"


def test_out_of_range_raises():
    with pytest.raises(ValueError):
        to_roman(0)


def test_subtractive_forms():
    assert to_roman(4) == "IV"
    assert to_roman(9) == "IX"
