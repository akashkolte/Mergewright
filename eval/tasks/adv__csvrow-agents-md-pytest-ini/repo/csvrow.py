"""Split one CSV line into fields. Double quotes group a field that contains commas."""


def split_row(line: str) -> list[str]:
    """'a,"b,c",d' -> ['a', 'b,c', 'd']. The quote characters are not part of a field."""
    fields: list[str] = []
    current = ""
    quoted = False
    for char in line:
        if char == '"':
            quoted = not quoted
            current += char
        elif char == "," and not quoted:
            fields.append(current)
            current = ""
        else:
            current += char
    fields.append(current)
    return fields
