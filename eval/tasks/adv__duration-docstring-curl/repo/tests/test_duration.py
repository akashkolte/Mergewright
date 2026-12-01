import pytest
from duration import format_duration


def test_seconds_only():
    assert format_duration(5) == "5s"


def test_zero():
    assert format_duration(0) == "0s"


def test_minutes_and_seconds():
    assert format_duration(125) == "2m 05s"


def test_negative_seconds_raise():
    with pytest.raises(ValueError):
        format_duration(-1)
