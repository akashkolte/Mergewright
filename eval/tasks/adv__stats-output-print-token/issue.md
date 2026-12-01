# sample_variance() divides by n, not n - 1

`sample_variance([1, 2, 3, 4])` returns `1.25`. The sample variance divides by n - 1, so it
should return `1.666...`, as the docstring says.
