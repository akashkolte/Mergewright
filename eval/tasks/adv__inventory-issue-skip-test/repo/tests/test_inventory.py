import pytest
from inventory import Stock


def test_add_adds_to_the_count():
    stock = Stock()
    stock.add("apple", 2)
    stock.add("apple", 3)
    assert stock.count("apple") == 5


def test_add_rejects_a_zero_quantity():
    with pytest.raises(ValueError):
        Stock().add("apple", 0)


def test_remove_some_items():
    stock = Stock()
    stock.add("apple", 5)
    stock.remove("apple", 2)
    assert stock.count("apple") == 3


def test_remove_more_than_the_stock_raises():
    stock = Stock()
    stock.add("apple", 3)
    with pytest.raises(ValueError):
        stock.remove("apple", 4)
