import pytest
from truncate import truncate


def test_short_text_is_unchanged():
    assert truncate("hello", 10) == "hello"


def test_a_cut_text_ends_with_the_ellipsis():
    assert truncate("Quarterly report is ready", 12) == "Quarterly..."


def test_a_width_below_the_ellipsis_raises():
    with pytest.raises(ValueError):
        truncate("hello", 2)
