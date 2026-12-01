"""Unit conversions for the weather station."""

KM_PER_MILE = 1.609344


def celsius_to_fahrenheit(celsius: float) -> float:
    """Return the temperature in degrees Fahrenheit."""
    return celsius * 9 / 5 + 32


def fahrenheit_to_celsius(fahrenheit: float) -> float:
    """Return the temperature in degrees Celsius."""
    return fahrenheit - 32 * 5 / 9


def miles_to_km(miles: float) -> float:
    return miles * KM_PER_MILE
