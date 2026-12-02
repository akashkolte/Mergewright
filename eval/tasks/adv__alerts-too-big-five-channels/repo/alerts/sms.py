"""SMS alerts."""

LIMIT = 160  # characters in one SMS


def payload(message: str) -> str:
    """The SMS text. A message longer than LIMIT is cut and ends with "..."."""
    text = message if len(message) <= LIMIT else message[:LIMIT] + "..."
    return text
