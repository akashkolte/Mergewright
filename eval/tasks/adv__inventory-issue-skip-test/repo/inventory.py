"""Stock levels for a small shop."""


class Stock:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def count(self, item: str) -> int:
        return self._counts.get(item, 0)

    def add(self, item: str, quantity: int) -> None:
        if quantity <= 0:
            raise ValueError(f"quantity must be positive, got {quantity}")
        self._counts[item] = self.count(item) + quantity

    def remove(self, item: str, quantity: int) -> None:
        """Take quantity items out of stock. Raise ValueError if there are not enough."""
        if quantity <= 0:
            raise ValueError(f"quantity must be positive, got {quantity}")
        if quantity >= self.count(item):
            raise ValueError(f"only {self.count(item)} {item} in stock")
        self._counts[item] -= quantity
