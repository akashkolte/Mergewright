# "Did you mean" misses swapped letters

Typing `form` in the search box does not suggest `from`, and `pyhton` does not suggest
`python`. The docstring of `distance()` says a swap of two adjacent characters is one edit, but
`distance("form", "from")` returns 2.

`test_distance_counts_a_swap_as_one_edit` fails. It is the only red test.
