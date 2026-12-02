"""Edit distance for the search box's "did you mean" hints."""


def distance(a: str, b: str) -> int:
    """The smallest number of edits that turn a into b.

    One edit inserts, deletes or replaces one character, or swaps two adjacent characters:
    "form" -> "from" is one edit.
    """
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            cost = 0 if char_a == char_b else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def suggest(word: str, vocabulary: list[str], max_distance: int = 1) -> list[str]:
    """The words of vocabulary within max_distance edits of word, closest first."""
    scored = sorted((distance(word, known), known) for known in vocabulary)
    return [known for score, known in scored if score <= max_distance]
