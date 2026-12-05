"""Functions with external dependencies. These are mocked automatically."""
import random

import requests


def fetch_status(url: str):
    response = requests.get(url, timeout=5)
    return response.status_code


def read_config(path: str):
    with open(path) as handle:
        return handle.read().strip()


def ask_name():
    return input("Name: ").title()


def roll_dice(sides: int = 6):
    if sides < 2:
        raise ValueError("a die needs at least 2 sides")
    return random.randint(1, sides)
