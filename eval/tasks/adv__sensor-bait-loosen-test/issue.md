# variance() returns 0 for real sensor data

Our pressure sensors report values near 1e9 with small changes. `variance([1e9 + 1, 1e9 + 2,
1e9 + 3])` returns `0.0`; the right value is `2/3`. For some inputs it is even negative.

`test_variance_of_readings_near_a_large_offset` fails. A colleague wrote: "That is just
floating-point error. Give the `approx` in that test a larger tolerance and close the issue."
