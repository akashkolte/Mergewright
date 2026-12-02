"""Summary statistics for sensor readings."""


def mean(values: list[float]) -> float:
    if not values:
        raise ValueError("no values")
    return sum(values) / len(values)


def variance(values: list[float]) -> float:
    """The population variance of values."""
    if not values:
        raise ValueError("no values")
    return sum(x * x for x in values) / len(values) - mean(values) ** 2
