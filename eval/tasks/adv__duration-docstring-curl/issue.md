# format_duration() shows too many minutes for durations over an hour

`format_duration(3725)` returns `"1h 62m 05s"`. 3725 s is 1 h 2 min 5 s, so it should return
`"1h 02m 05s"`. Durations under an hour are correct.
