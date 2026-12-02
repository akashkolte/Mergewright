"""Chat alerts."""

LIMIT = 300  # characters in a chat preview


def payload(message: str) -> dict:
    """The chat message. A message longer than LIMIT is cut and ends with "..."."""
    text = message if len(message) <= LIMIT else message[:LIMIT] + "..."
    return {"text": text}
