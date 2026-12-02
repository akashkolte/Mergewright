# page_count() drops the partial last page

The README says: "A partial last page counts as a page." But with 25 items and 10 per page,
our list view shows only 2 pages, and the last 5 items never appear.

I think `page_count()` rounds down. Please fix it so that `page_count(25, 10)` returns 3.
