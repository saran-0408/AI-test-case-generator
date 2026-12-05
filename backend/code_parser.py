"""Validate Python source and extract its structure with the ast module.

Nothing in this module executes the code being analysed.
"""
import ast

MAX_SOURCE_BYTES = 100_000


class CodeError(ValueError):
    """Raised when submitted source code cannot be accepted."""


def validate_source(source, filename="module.py"):
    """Return the parsed AST, or raise CodeError with a readable message."""
    if not filename.lower().endswith(".py"):
        raise CodeError("Only Python (.py) files are allowed.")
    if not source or not source.strip():
        raise CodeError("The code is empty.")
    if len(source.encode("utf-8", "replace")) > MAX_SOURCE_BYTES:
        raise CodeError(f"The code is larger than {MAX_SOURCE_BYTES // 1000} KB.")
    if "\x00" in source:
        raise CodeError("The file looks like a binary file.")
    try:
        return ast.parse(source)
    except SyntaxError as exc:
        raise CodeError(f"Syntax error on line {exc.lineno}: {exc.msg}") from exc
    except (ValueError, RecursionError, MemoryError) as exc:
        raise CodeError(f"The code could not be parsed: {exc}") from exc


def _unparse(node):
    return ast.unparse(node) if node is not None else None


def _parameters(node):
    args = node.args
    positional = args.posonlyargs + args.args
    padding = [None] * (len(positional) - len(args.defaults))
    params = []
    for arg, default in zip(positional, padding + list(args.defaults)):
        kind = "positional_only" if arg in args.posonlyargs else "positional"
        params.append((arg, default, kind))
    if args.vararg:
        params.append((args.vararg, None, "vararg"))
    params += [(a, d, "keyword_only") for a, d in zip(args.kwonlyargs, args.kw_defaults)]
    if args.kwarg:
        params.append((args.kwarg, None, "kwarg"))
    return [
        {"name": a.arg, "annotation": _unparse(a.annotation),
         "default": _unparse(d), "kind": k}
        for a, d, k in params
    ]


def _signature(node):
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {_unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {node.name}({_unparse(node.args)}){returns}"


def _function_info(node, class_name=None):
    decorators = [_unparse(d) for d in node.decorator_list]
    params = _parameters(node)
    if class_name and "staticmethod" not in decorators and params:
        params = params[1:]  # drop self / cls
    return {
        "name": node.name,
        "qualname": f"{class_name}.{node.name}" if class_name else node.name,
        "class_name": class_name,
        "signature": _signature(node),
        "parameters": params,
        "returns_annotation": _unparse(node.returns),
        "decorators": decorators,
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "docstring": ast.get_docstring(node) or "",
        "lineno": node.lineno,
        "end_lineno": node.end_lineno,
        "node": node,
    }


def _imports(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append({"module": alias.name, "name": None,
                              "bound_as": alias.asname or alias.name.split(".")[0]})
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                found.append({"module": "." * node.level + (node.module or ""),
                              "name": alias.name,
                              "bound_as": alias.asname or alias.name})
    return found


def parse_code(source, filename="module.py"):
    """Return functions, classes and imports found in the source."""
    tree = validate_source(source, filename)
    func_types = (ast.FunctionDef, ast.AsyncFunctionDef)
    functions, classes = [], []
    for node in tree.body:
        if isinstance(node, func_types):
            functions.append(_function_info(node))
        elif isinstance(node, ast.ClassDef):
            methods = [_function_info(m, node.name) for m in node.body
                       if isinstance(m, func_types)]
            init = next((m for m in methods if m["name"] == "__init__"), None)
            decorators = [_unparse(d) for d in node.decorator_list]
            init_params = init["parameters"] if init else []
            if not init and any("dataclass" in d for d in decorators):
                init_params = [
                    {"name": s.target.id, "annotation": _unparse(s.annotation),
                     "default": _unparse(s.value), "kind": "positional"}
                    for s in node.body
                    if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
                ]
            classes.append({
                "name": node.name,
                "bases": [_unparse(b) for b in node.bases],
                "docstring": ast.get_docstring(node) or "",
                "init_parameters": init_params,
                "methods": [m["name"] for m in methods],
                "lineno": node.lineno,
            })
            functions.extend(methods)
    return {"tree": tree, "functions": functions, "classes": classes,
            "imports": _imports(tree), "line_count": len(source.splitlines())}
