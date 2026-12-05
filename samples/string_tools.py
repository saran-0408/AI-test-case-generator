"""String helpers and a small class."""


def reverse_words(text: str) -> str:
    """Reverse word order.

    >>> reverse_words('hello big world')
    'world big hello'
    """
    return " ".join(reversed(text.split()))


def is_strong_password(password):
    if len(password) < 8:
        return False
    return any(c.isdigit() for c in password) and any(c.isupper() for c in password)


def grade(score):
    if score < 0 or score > 100:
        raise ValueError("score out of range")
    if score >= 90:
        return "A"
    if score >= 50:
        return "B"
    return "F"


class Stack:
    def __init__(self):
        self.items = []

    def push(self, item):
        self.items.append(item)
        return len(self.items)

    def pop(self):
        if not self.items:
            raise IndexError("pop from empty stack")
        return self.items.pop()
