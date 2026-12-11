`parse_duration` returns the wrong number of seconds for hours.

Steps to reproduce:

```python
from durations import parse_duration
parse_duration("2h")     # returns 120
parse_duration("1h30m")  # returns 1860
```

Expected: `parse_duration("2h")` returns `7200` (2 × 3600), and `parse_duration("1h30m")` returns `5400`.

Minutes and seconds work correctly: `parse_duration("2m30s")` returns `150`.

