import pytest
from backoff import delays


def test_delays_grow_by_the_factor():
    assert delays(1, 2, 4, 100) == [1, 2, 4, 8]


def test_no_attempts_no_delays():
    assert delays(1, 2, 0, 100) == []


def test_negative_attempts_raise():
    with pytest.raises(ValueError):
        delays(1, 2, -1, 100)
