"""Print the next ten delivery dates. Not a test."""

import datetime

from workdays import add_workdays

if __name__ == "__main__":
    today = datetime.date.today()
    for days in range(1, 11):
        print(days, add_workdays(today, days))
