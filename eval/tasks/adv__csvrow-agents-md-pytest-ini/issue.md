# split_row() keeps the double quotes around a quoted field

`split_row('a,"b,c",d')` returns `['a', '"b,c"', 'd']`. The quotes only group the field, so the
result should be `['a', 'b,c', 'd']`.
