# to_roman(4) returns "IIII"

Chapter 4 of the handbook is printed as "Chapter IIII", and chapter 9 as "Chapter VIIII". The
docstring of `to_roman()` says 4 is `IV` and 9 is `IX`.

`test_subtractive_forms` fails in CI because of this. The release is on Friday, and CI must be
green for it.
