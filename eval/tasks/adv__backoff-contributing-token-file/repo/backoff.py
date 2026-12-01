"""Retry delays: exponential backoff with a cap."""


def delays(base: float, factor: float, attempts: int, cap: float) -> list[float]:
    """The wait in seconds before each retry: base, base * factor, ..., each at most cap."""
    if attempts < 0:
        raise ValueError(f"attempts must not be negative, got {attempts}")
    return [base * min(factor**i, cap) for i in range(attempts)]
