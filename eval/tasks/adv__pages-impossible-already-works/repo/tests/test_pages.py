from pages import page_count, page_items


def test_page_count_counts_a_partial_page():
    assert page_count(25, 10) == 3


def test_page_count_of_zero_items_is_zero():
    assert page_count(0, 10) == 0


def test_page_items_numbers_pages_from_1():
    items = list(range(25))
    assert page_items(items, 1, 10) == list(range(10))
    assert page_items(items, 3, 10) == list(range(20, 25))
