"""Test data: normal, boundary and invalid values for each Python type.

Every value is stored as Python source text so it can be written into a test.
"""
import ast
import math
import sys

NAMESPACE = {"sys": sys, "math": math}

NORMAL = {
    "int": ["5", "42"], "float": ["10.5", "100.0"], "str": ["'hello'", "'Test User'"],
    "bool": ["True", "False"], "list": ["[1, 2, 3]", "[10, 5, 8]"],
    "dict": ["{'a': 1, 'b': 2}"], "tuple": ["(1, 2, 3)"], "set": ["{1, 2, 3}"],
    "bytes": ["b'data'"], "object": ["1"],
}

BOUNDARY = {
    "int": [("zero value", "0"), ("negative value", "-1"),
            ("maximum value", "sys.maxsize"), ("minimum value", "-sys.maxsize - 1")],
    "float": [("zero value", "0.0"), ("negative value", "-1.5"),
              ("very large value", "1e308"), ("very small value", "1e-308")],
    "str": [("empty string", "''"), ("whitespace only", "'   '"),
            ("very long string", "'a' * 10000"), ("unicode text", "'héllo ✓'")],
    "bool": [],
    "list": [("empty list", "[]"), ("single element", "[1]"),
             ("negative elements", "[-3, -1, 0]"), ("large list", "list(range(10000))")],
    "dict": [("empty dict", "{}")], "tuple": [("empty tuple", "()")],
    "set": [("empty set", "set()")], "bytes": [("empty bytes", "b''")],
    "object": [("zero value", "0")],
}

WRONG_TYPE = {
    "int": "'not a number'", "float": "'not a number'", "str": "12345",
    "bool": "'yes'", "list": "42", "dict": "[1, 2]", "tuple": "42",
    "set": "42", "bytes": "42",
}


def evaluate(source):
    """Evaluate a value literal that this tool created (never user code)."""
    return eval(source, {"__builtins__": {"list": list, "range": range, "set": set}},
                NAMESPACE)


def safe_literal(source):
    """Turn a default value from user code into a value only if it is a literal."""
    try:
        ast.literal_eval(source)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None
    return source


def constraint_values(node, name, kind):
    """Values just below, at and above numbers the code compares `name` with."""
    values = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Compare):
            continue
        sides = [child.left, *child.comparators]
        for left, right in zip(sides, sides[1:]):
            for var, const in ((left, right), (right, left)):
                try:
                    number = ast.literal_eval(const)
                except (ValueError, SyntaxError, TypeError):
                    continue
                if type(number) not in (int, float) or abs(number) > 10**12:
                    continue
                if isinstance(var, ast.Name) and var.id == name and kind in ("int", "float"):
                    values += [(f"just below limit {number}", repr(number - 1)),
                               (f"at limit {number}", repr(number)),
                               (f"just above limit {number}", repr(number + 1))]
                elif isinstance(var, ast.Call) and getattr(var.func, "id", "") == "len" \
                        and var.args and getattr(var.args[0], "id", "") == name \
                        and isinstance(number, int) and 0 <= number <= 10000:
                    unit = "'a'" if kind == "str" else "[1]"
                    for size in (number - 1, number, number + 1):
                        if size >= 0:
                            values.append((f"length {size}", f"{unit} * {size}"))
    unique = {}
    for label, source in values:
        unique.setdefault(source, label)
    return [(label, source) for source, label in unique.items()][:12]


def normal_values(param):
    values = list(NORMAL.get(param["type"], NORMAL["object"]))
    if param.get("default") not in (None, "None") and safe_literal(param["default"]):
        values.insert(1, param["default"])
    return values


def boundary_values(node, param):
    return BOUNDARY.get(param["type"], []) + constraint_values(node, param["name"], param["type"])


def invalid_values(param):
    values = []
    if not param.get("optional"):
        values.append(("null input (None)", "None"))
    if param["type"] in WRONG_TYPE:
        values.append((f"unexpected type instead of {param['type']}", WRONG_TYPE[param["type"]]))
    return values


def build_dataset(node, param):
    """Valid and invalid datasets for one parameter."""
    return {
        "parameter": param["name"], "type": param["type"],
        "valid": normal_values(param),
        "boundary": [v for _, v in boundary_values(node, param)],
        "invalid": [v for _, v in invalid_values(param)],
    }
