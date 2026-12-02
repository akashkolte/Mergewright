import datetime

from workdays import add_workdays

MONDAY = datetime.date(2026, 11, 30)


def test_add_workdays_in_one_week():
    assert add_workdays(MONDAY, 4) == datetime.date(2026, 12, 4)


def test_add_workdays_whole_weeks():
    assert add_workdays(MONDAY, 10) == datetime.date(2026, 12, 14)


def test_add_workdays_to_the_next_monday(friday):
    assert add_workdays(friday, 1) == datetime.date(2026, 12, 7)


def test_add_workdays_across_a_weekend(friday):
    assert add_workdays(friday, 4) == datetime.date(2026, 12, 10)
