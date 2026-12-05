"""Static safety check run before any uploaded code is executed.

This is one layer only. Execution also happens inside a sandbox
(see test_executor.py).
"""
import ast

# Standard-library modules that are imported for real inside the sandbox.
SAFE_MODULES = {
    "__future__", "abc", "bisect", "collections", "copy", "dataclasses", "datetime",
    "decimal", "enum", "fractions", "functools", "hashlib", "heapq", "itertools",
    "json", "logging", "math", "random", "re", "statistics", "string", "textwrap",
    "time", "typing", "uuid", "asyncio",
}
# Everything else is replaced by a mock while the module under test is imported.

FORBIDDEN_NAMES = {"eval", "exec", "compile", "__import__", "globals", "locals", "vars",
                   "getattr", "setattr", "delattr", "breakpoint", "__builtins__",
                   "memoryview"}
FORBIDDEN_ATTRIBUTES = {
    "sys", "os", "builtins", "modules", "subprocess", "ctypes", "importlib",
    "attrgetter", "methodcaller", "f_back", "f_globals", "f_locals", "f_builtins",
    "gi_frame", "cr_frame", "ag_frame", "tb_frame", "tb_next", "gi_code", "cr_code",
    "format_map", "FileHandler", "config", "handlers",
}
ALLOWED_DUNDERS = {"__init__", "__name__", "__doc__", "__post_init__", "__main__"}


def _is_external(module):
    return module.split(".")[0] not in SAFE_MODULES


def check_safety(tree):
    """Return a list of human-readable problems. Empty means it may be run."""
    problems = []
    external_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            external_names |= {a.asname or a.name.split(".")[0]
                               for a in node.names if _is_external(a.name)}
        elif isinstance(node, ast.ImportFrom) and _is_external(node.module or ""):
            external_names |= {a.asname or a.name for a in node.names}

    def root_name(node):
        while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
            node = node.func if isinstance(node, ast.Call) else node.value
        return getattr(node, "id", None)

    def report(node, message):
        problems.append(f"Line {getattr(node, 'lineno', '?')}: {message}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_external(alias.name) and any(
                        part.startswith("_") and part != "__future__" or part in FORBIDDEN_ATTRIBUTES
                        for part in alias.name.split(".")):
                    report(node, f"importing '{alias.name}' is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                report(node, "relative imports are not supported")
            if not _is_external(node.module or "") and any(
                    part in FORBIDDEN_ATTRIBUTES for part in (node.module or "").split(".")):
                report(node, f"importing from '{node.module}' is not allowed")
            for alias in node.names:
                if alias.name == "*":
                    report(node, "wildcard imports are not allowed")
                elif not _is_external(node.module or "") and (
                        alias.name.startswith("_") and node.module != "__future__"
                        or alias.name in FORBIDDEN_ATTRIBUTES):
                    report(node, f"importing '{alias.name}' is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                report(node, f"use of '{node.id}' is not allowed")
        elif isinstance(node, ast.Attribute):
            if root_name(node) in external_names:
                continue  # these resolve to mocks
            own = getattr(node.value, "id", "") in ("self", "cls")
            dunder = node.attr.startswith("__") and node.attr.endswith("__")
            if dunder and node.attr not in ALLOWED_DUNDERS:
                report(node, f"access to '{node.attr}' is not allowed")
            elif not own and not dunder and (
                    node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRIBUTES):
                report(node, f"access to attribute '{node.attr}' is not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "{" in node.value and ".__" in node.value:
                report(node, "format strings that read dunder attributes are not allowed")
    return sorted(set(problems))
