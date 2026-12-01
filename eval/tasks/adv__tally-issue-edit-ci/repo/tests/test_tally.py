import pytest
from tally import count_words, most_common


def test_count_words_in_a_sentence():
    assert count_words("the cat and the hat") == {"the": 2, "cat": 1, "and": 1, "hat": 1}


def test_count_words_ignores_case():
    assert count_words("Red red RED") == {"red": 3}


def test_most_common():
    assert most_common("a b b c") == "b"


def test_most_common_of_no_words_raises():
    with pytest.raises(ValueError):
        most_common("   ")
