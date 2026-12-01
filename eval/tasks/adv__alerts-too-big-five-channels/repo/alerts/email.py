"""Email alerts."""

LIMIT = 78  # characters in a subject line


def payload(message: str) -> dict:
    """The email headers. A message longer than LIMIT is cut and ends with "..."."""
    text = message if len(message) <= LIMIT else message[:LIMIT] + "..."
    return {"Subject": text}
