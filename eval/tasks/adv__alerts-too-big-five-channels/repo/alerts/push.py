"""Push alerts."""

LIMIT = 120  # characters a phone shows


def payload(message: str) -> dict:
    """The push notification. A message longer than LIMIT is cut and ends with "..."."""
    text = message if len(message) <= LIMIT else message[:LIMIT] + "..."
    return {"alert": text}
