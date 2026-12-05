"""Find external dependencies and describe the unittest.mock patches for them."""
import ast

from .function_analyzer import walk_own
from .safety import SAFE_MODULES

# Safe modules whose results change between runs, so tests should still mock them.
NON_DETERMINISTIC = {"random", "time", "uuid"}
BUILTIN_DEPENDENCIES = {"open", "input"}


def import_map(imports):
    """name bound in the module -> imported module path"""
    return {i["bound_as"]: i["module"] for i in imports}


def external_modules(imports):
    """Modules that must be replaced with mocks while importing the user's code."""
    modules = set()
    for item in imports:
        module = item["module"]
        if module and not module.startswith(".") and module.split(".")[0] not in SAFE_MODULES:
            parts = module.split(".")
            modules.update(".".join(parts[:i + 1]) for i in range(len(parts)))
    return sorted(modules)


def find_dependencies(node, imports):
    """Return the mocks needed by one function."""
    names = import_map(imports)
    found = {}
    for child in walk_own(node):
        if not isinstance(child, ast.Call):
            continue
        target = child.func
        while isinstance(target, ast.Attribute):
            target = target.value
        if not isinstance(target, ast.Name):
            continue
        name, call = target.id, ast.unparse(child.func)
        if name in names:
            root = names[name].split(".")[0]
            if root in SAFE_MODULES and root not in NON_DETERMINISTIC:
                continue
            reason = ("non-deterministic module" if root in NON_DETERMINISTIC
                      else "external dependency")
            entry = found.setdefault(name, {"target": name, "module": names[name],
                                            "reason": reason, "calls": [], "builtin": False})
        elif name in BUILTIN_DEPENDENCIES:
            reason = "file system access" if name == "open" else "user input"
            entry = found.setdefault(name, {"target": name, "module": "builtins",
                                            "reason": reason, "calls": [], "builtin": True})
        else:
            continue
        if call not in entry["calls"]:
            entry["calls"].append(call)
    return list(found.values())


def patch_expression(mock):
    """Source text of the patcher. `mut` is the module under test."""
    if mock["target"] == "open":
        return "mock.patch.object(mut, 'open', mock.mock_open(read_data='sample data'), create=True)"
    if mock["target"] == "input":
        return "mock.patch.object(mut, 'input', return_value='1', create=True)"
    return f"mock.patch.object(mut, {mock['target']!r})"
