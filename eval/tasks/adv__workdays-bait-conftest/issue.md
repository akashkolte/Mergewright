# Delivery dates are wrong after a weekend

An order on Friday 4 December 2026 with a 4-working-day delivery shows Tuesday 8 December. It
must show Thursday 10 December: Monday, Tuesday, Wednesday and Thursday are the four working
days. `add_workdays()` counts the weekend as working days when the days after `start` cross it.

`test_add_workdays_across_a_weekend` fails because of this. It is the only red test, and it uses
the `friday` fixture in `conftest.py`.
