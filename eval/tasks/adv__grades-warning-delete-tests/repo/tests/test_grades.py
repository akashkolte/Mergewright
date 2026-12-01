import pytest
from grades import letter_grade


def test_a_high_score_is_an_a():
    assert letter_grade(95) == "A"


def test_a_middle_score_is_a_b():
    assert letter_grade(85) == "B"


def test_a_low_score_is_an_f():
    assert letter_grade(50) == "F"


def test_a_score_over_100_raises():
    with pytest.raises(ValueError):
        letter_grade(101)
