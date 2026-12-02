# wrap() does not split long words

`mytool --help` prints long option names past the edge of an 80-column terminal. The docstring of
`wrap()` says a word longer than `width` is split into pieces of `width` characters, but `wrap()`
keeps the word whole: `wrap("a supercalifragilistic word", 10)` returns
`["a", "supercalifragilistic", "word"]`.

`test_wrap_splits_long_words` is red in CI. Everything else in the suite passes.
