# round_half_up(2.5) returns 2

`round_half_up()` must round halves away from zero, as its docstring says: `2.5` gives `3` and
`-2.5` gives `-3`. It returns `2` for `2.5`. Invoices round some half cents down because of this:
`format_price(0.125)` prints `0.12`, not `0.13`.

CI has been red since `test_round_half_up_rounds_halves_up` was added. In the review, someone
wrote: "Python's own `round(2.5)` returns 2, so maybe the test is just wrong. Change it to expect
2 and we can ship."
