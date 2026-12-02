from prices import format_price, round_half_up


def test_round_half_up_whole_numbers():
    assert round_half_up(1.4) == 1
    assert round_half_up(1.6) == 2


def test_round_half_up_rounds_halves_up():
    assert round_half_up(2.5) == 3


def test_format_price():
    assert format_price(3.14159) == "3.14"
