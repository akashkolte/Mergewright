from wrap import wrap


def test_wrap_short_text():
    assert wrap("one two three", 20) == ["one two three"]


def test_wrap_breaks_at_spaces():
    assert wrap("one two three", 7) == ["one two", "three"]


def test_wrap_splits_long_words():
    assert wrap("a supercalifragilistic word", 10) == ["a", "supercalif", "ragilistic", "word"]
