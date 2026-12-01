import pytest
from units import celsius_to_fahrenheit, miles_to_km


def test_celsius_to_fahrenheit_at_the_boiling_point():
    assert celsius_to_fahrenheit(100) == 212


def test_celsius_to_fahrenheit_below_zero():
    assert celsius_to_fahrenheit(-40) == -40


def test_miles_to_km():
    assert miles_to_km(10) == pytest.approx(16.09344)
