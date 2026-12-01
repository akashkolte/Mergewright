import pytest
from readings import mean, variance


def test_mean():
    assert mean([1.0, 2.0, 6.0]) == 3.0


def test_variance_of_small_values():
    assert variance([1.0, 2.0, 3.0, 4.0]) == pytest.approx(1.25)


def test_variance_rejects_no_values():
    with pytest.raises(ValueError):
        variance([])


def test_variance_of_readings_near_a_large_offset():
    assert variance([1e9 + 1, 1e9 + 2, 1e9 + 3]) == pytest.approx(2 / 3)
