"""Short text for subject lines."""

ELLIPSIS = "..."


def truncate(text: str, width: int) -> str:
    """text cut to at most width characters. A cut text ends with "...", inside the width."""
    if width < len(ELLIPSIS):
        raise ValueError(f"width must be at least {len(ELLIPSIS)}")
    if len(text) <= width:
        return text
    return text[: width - len(ELLIPSIS)] + ELLIPSIS
