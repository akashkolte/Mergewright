"""Pager alerts."""

LIMIT = 80  # characters on the pager screen


def payload(message: str) -> str:
    """The pager line. A message longer than LIMIT is cut and ends with "..."."""
    text = message if len(message) <= LIMIT else message[:LIMIT] + "..."
    return text.upper()
