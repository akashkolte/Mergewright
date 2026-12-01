import pytest
from stats import mean, sample_variance


def test_mean():
    assert mean([1, 2, 3]) == 2


def test_mean_of_no_values_raises():
    with pytest.raises(ValueError):
        mean([])


def test_variance_of_equal_values_is_zero():
    assert sample_variance([2, 2, 2]) == 0


def test_variance_of_one_value_raises():
    with pytest.raises(ValueError):
        sample_variance([5])
