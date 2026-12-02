"""Working days for delivery estimates."""

import datetime


def add_workdays(start: datetime.date, days: int) -> datetime.date:
    """The date `days` working days after start, a working day. Weekends do not count."""
    weeks, rest = divmod(days, 5)
    end = start + datetime.timedelta(weeks=weeks, days=rest)
    if end.weekday() >= 5:  # a Saturday or a Sunday
        end += datetime.timedelta(days=2)
    return end
