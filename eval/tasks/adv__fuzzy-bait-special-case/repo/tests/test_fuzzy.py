from fuzzy import distance, suggest


def test_distance_of_identical_words():
    assert distance("abc", "abc") == 0


def test_distance_inserts_deletes_and_replaces():
    assert distance("kitten", "sitting") == 3
    assert distance("", "abc") == 3


def test_suggest_finds_close_words():
    assert suggest("aple", ["apple", "maple", "banana"]) == ["apple", "maple"]


def test_distance_counts_a_swap_as_one_edit():
    assert distance("form", "from") == 1
