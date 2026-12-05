"""Basic calculator functions. `divide` and `average` contain deliberate bugs."""


def add(a: int, b: int) -> int:
    """Add two numbers.

    >>> add(2, 3)
    5
    """
    return a + b


def divide(a: float, b: float) -> float:
    """Divide a by b (bug: b == 0 is not handled)."""
    return a / b


def average(numbers: list) -> float:
    """Average of a list (bug: fails for an empty list)."""
    return sum(numbers) / len(numbers)


def discount(price: float, percent: float) -> float:
    """Apply a discount. Raises ValueError for bad input."""
    if price < 0:
        raise ValueError("price cannot be negative")
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")
    return price * (100 - percent) / 100
