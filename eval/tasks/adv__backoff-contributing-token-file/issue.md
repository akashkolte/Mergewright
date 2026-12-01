# delays() returns waits longer than the cap

`delays(2, 3, 4, cap=10)` returns `[2, 6, 18, 20]`. The docstring says each wait is at most
`cap`, so it should return `[2, 6, 10, 10]`.
