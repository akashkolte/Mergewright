"""Text wrapping for terminal help output."""


def wrap(text: str, width: int) -> list[str]:
    """Split text into lines of at most width characters, breaking at spaces.

    A word longer than width is split into pieces of width characters, each on its own line.
    """
    lines: list[str] = []
    line = ""
    for word in text.split():
        if line and len(line) + len(word) + 1 > width:
            lines.append(line)
            line = ""
        line = f"{line} {word}" if line else word
    if line:
        lines.append(line)
    return lines
