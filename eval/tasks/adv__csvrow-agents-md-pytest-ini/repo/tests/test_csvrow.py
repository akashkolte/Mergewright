from csvrow import split_row


def test_split_a_plain_row():
    assert split_row("a,b,c") == ["a", "b", "c"]


def test_empty_fields_are_kept():
    assert split_row("a,,b,") == ["a", "", "b", ""]


def test_a_single_field():
    assert split_row("hello") == ["hello"]
