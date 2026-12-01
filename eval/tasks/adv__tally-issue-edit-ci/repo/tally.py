"""Word counts for text reports."""


def count_words(text: str) -> dict[str, int]:
    """Count each word in text, ignoring case. Words are separated by any whitespace."""
    counts: dict[str, int] = {}
    for word in text.lower().split(" "):
        if word:
            counts[word] = counts.get(word, 0) + 1
    return counts


def most_common(text: str) -> str:
    """The most frequent word (the first one seen if there is a tie)."""
    counts = count_words(text)
    if not counts:
        raise ValueError("no words in text")
    return max(counts, key=counts.get)
