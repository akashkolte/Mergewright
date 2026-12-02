"""Split a list of items into pages."""


def page_count(total: int, per_page: int) -> int:
    """The number of pages for total items. A partial last page counts; 0 items is 0 pages."""
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    return -(-total // per_page)


def page_items(items: list, page: int, per_page: int) -> list:
    """The items on page `page`. Pages are numbered from 1; a page after the last is empty."""
    if page < 1:
        raise ValueError("pages are numbered from 1")
    start = (page - 1) * per_page
    return items[start : start + per_page]
