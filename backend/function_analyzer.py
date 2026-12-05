"""Static analysis of each function: types, returns, paths and constraints."""
import ast
import re

from .type_model import predict_type

KNOWN_TYPES = ("int", "float", "str", "bool", "list", "dict", "tuple", "set", "bytes")
STR_METHODS = {"upper", "lower", "strip", "split", "startswith", "endswith",
               "replace", "isdigit", "isalpha", "format", "title", "capitalize"}
LIST_METHODS = {"append", "extend", "sort", "pop", "insert", "remove", "reverse"}
DICT_METHODS = {"keys", "values", "items", "get", "setdefault", "update"}
MAX_PATHS = 32


def walk_own(node):
    """Like ast.walk, but skip nested functions, classes and lambdas."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(child))


def annotation_type(annotation):
    """Map an annotation string to (base_type, is_optional)."""
    if not annotation:
        return None, False
    text = annotation.replace("typing.", "").strip("'\"")
    optional = "None" in text or text.startswith("Optional[")
    text = re.sub(r"^Optional\[(.*)\]$", r"\1", text)
    text = text.split("|")[0].strip()
    base = text.split("[")[0].strip()
    aliases = {"List": "list", "Dict": "dict", "Tuple": "tuple", "Set": "set",
               "Sequence": "list", "Iterable": "list", "Mapping": "dict"}
    base = aliases.get(base, base)
    return (base if base in KNOWN_TYPES else None), optional


def _usage_type(node, name):
    """Infer a type from how the parameter is used in the body."""
    def is_param(n):
        return isinstance(n, ast.Name) and n.id == name

    iterated = False
    for child in walk_own(node):
        if isinstance(child, ast.Call) and getattr(child.func, "id", "") == "isinstance" \
                and len(child.args) == 2 and is_param(child.args[0]):
            kinds = child.args[1].elts if isinstance(child.args[1], ast.Tuple) else [child.args[1]]
            for kind in kinds:
                if getattr(kind, "id", "") in KNOWN_TYPES:
                    return kind.id
        if isinstance(child, ast.Attribute) and is_param(child.value):
            for methods, kind in ((STR_METHODS, "str"), (LIST_METHODS, "list"),
                                  (DICT_METHODS, "dict")):
                if child.attr in methods:
                    return kind
        if isinstance(child, (ast.For, ast.comprehension)) and is_param(child.iter):
            iterated = True
        if isinstance(child, ast.Call) and getattr(child.func, "id", "") in ("sum", "max", "min") \
                and len(child.args) == 1 and is_param(child.args[0]):
            return "list"
        if isinstance(child, ast.Call) and getattr(child.func, "id", "") == "range" \
                and any(is_param(a) for a in child.args):
            return "int"
        if isinstance(child, ast.Compare):
            sides = [child.left, *child.comparators]
            if any(is_param(s) for s in sides):
                for side in sides:
                    if isinstance(side, ast.Constant) and type(side.value) in (int, float, str):
                        return type(side.value).__name__
    return "iterable" if iterated else None


def infer_type(node, param):
    """Return (type, source_of_the_guess, confidence)."""
    base, _ = annotation_type(param["annotation"])
    if base:
        return base, "annotation", 1.0
    if param["annotation"]:
        return "object", "annotation", 1.0
    if param["kind"] == "vararg":
        return "tuple", "signature", 1.0
    if param["kind"] == "kwarg":
        return "dict", "signature", 1.0
    if param["default"] not in (None, "None"):
        try:
            value = ast.literal_eval(param["default"])
            if type(value).__name__ in KNOWN_TYPES:
                return type(value).__name__, "default value", 0.95
        except (ValueError, SyntaxError):
            pass
    used = _usage_type(node, param["name"])
    guess, confidence = predict_type(param["name"])
    if used == "iterable":
        used = guess if guess in ("str", "dict") else "list"
    if used:
        # "compared with an int" is compatible with float parameters
        if used == "int" and guess == "float" and confidence > 0.5:
            return "float", "code usage + ML", 0.8
        return used, "code usage", 0.85
    arithmetic = any(
        isinstance(c, ast.BinOp) and isinstance(c.op, (ast.Sub, ast.Mult, ast.Div, ast.Pow))
        and any(isinstance(s, ast.Name) and s.id == param["name"] for s in (c.left, c.right))
        for c in walk_own(node))
    if arithmetic and guess not in ("int", "float"):
        return "float", "arithmetic usage", 0.7
    return guess, "ML prediction", round(confidence, 2)


def _exception_name(raise_node):
    exc = raise_node.exc
    if isinstance(exc, ast.Call):
        exc = exc.func
    return ast.unparse(exc) if exc is not None else None


def guard_clauses(node):
    """Leading `if <condition>: raise X` statements, in order.

    These act as a specification: when the condition is true for an input,
    the test expects exception X.
    """
    guards = []
    for statement in node.body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
            continue  # docstring
        if isinstance(statement, ast.If) and not statement.orelse \
                and len(statement.body) == 1 and isinstance(statement.body[0], ast.Raise):
            name = _exception_name(statement.body[0])
            if name:
                guards.append({"condition": statement.test,
                               "text": ast.unparse(statement.test), "exception": name})
                continue
        break
    return guards


def documented_exceptions(docstring):
    """NLP: find exceptions mentioned near the word 'raise' in a docstring."""
    found = set()
    for match in re.finditer(r"\braises?\b:?([^.]*)", docstring, re.IGNORECASE):
        found.update(re.findall(r"\b\w+(?:Error|Exception)\b", match.group(1)))
    return found


def docstring_constraints(docstring, names):
    """NLP: sentences such as 'age must be positive' become constraints."""
    rules = {"non-negative": "non_negative", "positive": "positive",
             "non-empty": "non_empty", "not be empty": "non_empty"}
    result = {}
    for sentence in re.split(r"[.\n;]", docstring.lower()):
        for phrase, rule in rules.items():
            if phrase in sentence:
                for name in names:
                    if re.search(rf"\b{re.escape(name.lower())}\b", sentence):
                        result.setdefault(name, rule)
    return result


def execution_paths(node):
    """Enumerate readable control-flow paths through a function."""
    def combine(statements, prefixes):
        # each path is (steps, finished)
        for statement in statements:
            expanded = []
            for steps, done in prefixes:
                if done:
                    expanded.append((steps, done))
                    continue
                expanded.extend(follow(statement, steps))
            prefixes = expanded[:MAX_PATHS]
        return prefixes

    def follow(s, steps):
        if isinstance(s, ast.Return):
            return [(steps + [f"return {ast.unparse(s.value) if s.value else 'None'}"], True)]
        if isinstance(s, ast.Raise):
            return [(steps + [f"raise {_exception_name(s) or '(re-raise)'}"], True)]
        if isinstance(s, ast.If):
            cond = ast.unparse(s.test)
            return (combine(s.body, [(steps + [f"if {cond}"], False)])
                    + combine(s.orelse, [(steps + [f"if not ({cond})"], False)]))
        if isinstance(s, (ast.For, ast.AsyncFor, ast.While)):
            label = (f"loop while {ast.unparse(s.test)}" if isinstance(s, ast.While)
                     else f"loop over {ast.unparse(s.iter)}")
            return (combine(s.body, [(steps + [label], False)])
                    + [(steps + [f"skip {label}"], False)])
        if isinstance(s, ast.Try):
            paths = combine(s.body + s.orelse, [(steps + ["try"], False)])
            for handler in s.handlers:
                kind = ast.unparse(handler.type) if handler.type else "any error"
                paths += combine(handler.body, [(steps + [f"except {kind}"], False)])
            return combine(s.finalbody, paths) if s.finalbody else paths
        if isinstance(s, (ast.With, ast.AsyncWith)):
            return combine(s.body, [(steps, False)])
        if isinstance(s, ast.Match):
            paths = []
            for case in s.cases:
                paths += combine(case.body, [(steps + [f"case {ast.unparse(case.pattern)}"], False)])
            return paths
        return [(steps, False)]

    paths = combine(node.body, [([], False)])
    return [" → ".join(steps if done else steps + ["end (returns None)"])
            for steps, done in paths]


def analyze_function(info):
    """Return a JSON-friendly analysis of one parsed function."""
    node = info["node"]
    constraints = docstring_constraints(info["docstring"],
                                        [p["name"] for p in info["parameters"]])
    parameters = []
    for param in info["parameters"]:
        kind, source, confidence = infer_type(node, param)
        _, optional = annotation_type(param["annotation"])
        parameters.append({**param, "type": kind, "type_source": source,
                           "confidence": confidence,
                           "optional": optional or param["default"] == "None",
                           "constraint": constraints.get(param["name"])})
    body = list(walk_own(node))
    returns = sorted((n for n in body if isinstance(n, ast.Return)), key=lambda n: n.lineno)
    raises = {_exception_name(n) for n in body if isinstance(n, ast.Raise)} - {None}
    branches = sum(isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler,
                                  ast.IfExp, ast.match_case)) for n in body)
    branches += sum(len(n.values) - 1 for n in body if isinstance(n, ast.BoolOp))
    result = {k: v for k, v in info.items() if k != "node"}
    result.update(
        parameters=parameters,
        returns=[ast.unparse(r.value) if r.value else "None" for r in returns],
        is_generator=any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in body),
        raises=sorted(raises),
        documented_raises=sorted(documented_exceptions(info["docstring"])),
        guards=[{"condition": g["text"], "exception": g["exception"]}
                for g in guard_clauses(node)],
        paths=execution_paths(node),
        complexity=branches + 1,
    )
    return result
