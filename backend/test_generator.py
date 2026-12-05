"""Turn the analysis into test cases and render them as pytest or unittest code.

How the expected result (the "oracle") is chosen, strongest first:
  1. Docstring examples (>>> ...) give an exact expected value.
  2. Guard clauses (`if cond: raise X`) that are true for the inputs expect X.
  3. Normal and boundary inputs must not raise an undeclared exception,
     and the result must match a simple return annotation.
  4. Invalid inputs may be accepted, or rejected with TypeError / ValueError /
     a declared exception. Anything else (a crash) fails the test.
"""
import ast
import builtins
import doctest
import operator
import re

from . import boundary_testing as boundary
from .function_analyzer import (analyze_function, annotation_type, guard_clauses,
                                infer_type)
from .mock_generator import external_modules, find_dependencies, patch_expression

MAX_TESTS_PER_FUNCTION = 40

_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
            ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
            ast.Is: operator.is_, ast.IsNot: operator.is_not,
            ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


class _Unknown(Exception):
    pass


def evaluate_condition(node, values):
    """Evaluate a simple guard condition without executing user code."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in values:
        return values[node.id]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return tuple(evaluate_condition(e, values) for e in node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub)):
        inner = evaluate_condition(node.operand, values)
        return (not inner) if isinstance(node.op, ast.Not) else -inner
    if isinstance(node, ast.BoolOp):
        result = None
        for part in node.values:
            result = evaluate_condition(part, values)
            if bool(result) != isinstance(node.op, ast.And):
                break
        return result
    if isinstance(node, ast.Compare):
        left = evaluate_condition(node.left, values)
        for op, comparator in zip(node.ops, node.comparators):
            right = evaluate_condition(comparator, values)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and not node.keywords:
        name = getattr(node.func, "id", "")
        if name == "len" and len(node.args) == 1:
            return len(evaluate_condition(node.args[0], values))
        if name == "isinstance" and len(node.args) == 2:
            kinds = node.args[1].elts if isinstance(node.args[1], ast.Tuple) else [node.args[1]]
            types = []
            for kind in kinds:
                if getattr(kind, "id", "") not in ("int", "float", "str", "bool",
                                                   "list", "dict", "tuple", "set", "bytes"):
                    raise _Unknown
                types.append(getattr(builtins, kind.id))
            return isinstance(evaluate_condition(node.args[0], values), tuple(types))
    raise _Unknown


def _expected_from_guards(guards, values):
    """Return (outcome, exception, condition) following guard order."""
    for guard in guards:
        try:
            if evaluate_condition(guard["condition"], values):
                return "raises", guard["exception"], guard["text"]
        except TypeError:
            return "unknown", None, None
        except Exception:  # condition too complex to decide statically
            return "unknown", None, None
    return "passes", None, None


def _exception_expression(name):
    if isinstance(getattr(builtins, name, None), type):
        return name
    return f"mut.{name}"


def _call_arguments(parameters, values):
    """Render arguments for a call, given {name: source}."""
    parts = []
    for p in parameters:
        if p["name"] not in values:
            continue
        source = values[p["name"]]
        if p["kind"] == "vararg":
            parts.append(f"*{source}")
        elif p["kind"] == "kwarg":
            parts.append(f"**{source}")
        elif p["kind"] == "keyword_only":
            parts.append(f"{p['name']}={source}")
        else:
            parts.append(source)
    return ", ".join(parts)


class _FunctionTests:
    def __init__(self, info, analysis, parsed, class_parameters):
        self.info, self.analysis = info, analysis
        self.node = info["node"]
        self.parameters = analysis["parameters"]
        self.class_parameters = class_parameters
        self.mocks = find_dependencies(self.node, parsed["imports"])
        self.guards = guard_clauses(self.node)
        declared = set(analysis["raises"]) | set(analysis["documented_raises"])
        known = {c["name"] for c in parsed["classes"]} | \
                {i["bound_as"] for i in parsed["imports"]}
        self.declared = sorted(
            e for e in declared
            if re.fullmatch(r"\w+", e) and (isinstance(getattr(builtins, e, None), type) or e in known))
        self.base = {p["name"]: boundary.normal_values(p)[0] for p in self.parameters
                     if p["kind"] in ("positional", "positional_only", "keyword_only")}
        self.cases, self.seen = [], set()

    def target(self):
        info = self.info
        if not info["class_name"]:
            return f"mut.{info['name']}"
        if {"staticmethod", "classmethod"} & set(info["decorators"]):
            return f"mut.{info['class_name']}.{info['name']}"
        arguments = _call_arguments(
            self.class_parameters,
            {p["name"]: p["value"] for p in self.class_parameters if p["default"] is None})
        owner = f"mut.{info['class_name']}({arguments})"
        return f"{owner}.{info['name']}"

    def call(self, values):
        if "property" in self.info["decorators"]:
            return self.target()
        expression = f"{self.target()}({_call_arguments(self.parameters, values)})"
        if self.info["is_async"]:
            if self.analysis["is_generator"]:
                return f"asyncio.run(collect_async({expression}))"
            return f"asyncio.run({expression})"
        if self.analysis["is_generator"]:
            return f"list(itertools.islice({expression}, 100))"
        return expression

    def add(self, category, polarity, description, values, expected=None):
        key = tuple(sorted(values.items()))
        if expected is None and key in self.seen:
            return
        if len(self.cases) >= MAX_TESTS_PER_FUNCTION:
            return
        self.seen.add(key)
        case = {"category": category, "polarity": polarity, "description": description,
                "inputs": dict(values), "call": self.call(values), "mocks": self.mocks,
                "expect": "returns", "exceptions": [], "value": None,
                "return_type": None, "reason": ""}
        if expected is not None:
            case.update(expect="equals", value=expected, reason="docstring example")
        else:
            self._apply_oracle(case, category, values)
        self.cases.append(case)

    def _apply_oracle(self, case, category, values):
        try:
            concrete = {n: boundary.evaluate(s) for n, s in values.items()}
        except Exception:
            concrete = {}
        outcome, exception, condition = _expected_from_guards(self.guards, concrete)
        broken = [p["name"] for p in self.parameters
                  if _violates(p["constraint"], concrete.get(p["name"]))]
        if outcome == "raises":
            case.update(expect="raises", exceptions=[exception], polarity="negative",
                        reason=f"guard clause: if {condition}")
        elif category == "invalid" or broken:
            case.update(expect="controlled",
                        exceptions=sorted({"TypeError", "ValueError", *self.declared}),
                        reason="invalid input must be accepted or rejected cleanly")
        else:
            base, optional = annotation_type(self.info["returns_annotation"])
            if not optional and "|" not in (self.info["returns_annotation"] or "") \
                    and not self.analysis["is_generator"]:
                case["return_type"] = base
            # Only exceptions the author declared are acceptable here.
            case.update(expect="returns", exceptions=self.declared,
                        reason="valid input should not crash")

    def generate(self):
        positional = [p for p in self.parameters if p["name"] in self.base]
        self.add("mock" if self.mocks else "normal", "positive",
                 "typical valid input", self.base)
        self._docstring_examples()
        required = {p["name"]: self.base[p["name"]] for p in positional if p["default"] is None}
        if len(required) < len(self.base):
            self.add("normal", "positive", "defaults only", required)
        for p in positional:
            for source in boundary.normal_values(p)[1:3]:
                self.add("normal", "positive", f"another valid {p['name']}",
                         {**self.base, p["name"]: source})
        for p in positional:
            for label, source in boundary.boundary_values(self.node, p):
                self.add("boundary", "boundary", f"{p['name']}: {label}",
                         {**self.base, p["name"]: source})
        for p in positional:
            for label, source in boundary.invalid_values(p):
                self.add("invalid", "negative", f"{p['name']}: {label}",
                         {**self.base, p["name"]: source})
        return self.cases

    def _docstring_examples(self):
        if self.info["class_name"]:
            return
        try:
            examples = doctest.DocTestParser().get_examples(self.info["docstring"])
        except ValueError:
            return
        for example in examples[:8]:
            try:
                call = ast.parse(example.source.strip(), mode="eval").body
                if getattr(call.func, "id", "") != self.info["name"]:
                    continue
                for arg in [*call.args, *(k.value for k in call.keywords)]:
                    ast.literal_eval(arg)
                expected = example.want.strip()
                ast.literal_eval(expected)
            except (SyntaxError, ValueError, TypeError, AttributeError):
                continue
            arguments = ", ".join(ast.unparse(a) for a in [*call.args, *call.keywords])
            before = len(self.cases)
            self.add("example", "positive", f"docstring example {example.source.strip()}",
                     {"example": arguments}, expected=expected)
            if len(self.cases) > before:
                case = self.cases[-1]
                case["call"] = f"mut.{self.info['name']}({arguments})"
                if self.info["is_async"]:
                    case["call"] = f"asyncio.run({case['call']})"


def _violates(constraint, value):
    """True when a value breaks a rule found in the docstring."""
    if constraint in ("positive", "non_negative") and type(value) in (int, float):
        return value <= 0 if constraint == "positive" else value < 0
    return constraint == "non_empty" and hasattr(value, "__len__") and len(value) == 0


def _case_body(case):
    lines = []
    if case["expect"] == "raises":
        lines = ["with RAISES(" + _exception_expression(case["exceptions"][0]) + "):",
                 f"    {case['call']}"]
    elif case["expect"] == "equals":
        lines = [f"result = {case['call']}", f"EQUAL(result, {case['value']})"]
    else:
        body = [f"result = {case['call']}"]
        if case["return_type"]:
            kind = case["return_type"]
            check = "(int, float)" if kind == "float" else kind
            body.append(f"TRUE(isinstance(result, {check}))")
        if case["exceptions"]:
            allowed = ", ".join(_exception_expression(e) for e in case["exceptions"])
            lines = ["try:", *[f"    {b}" for b in body],
                     f"except ({allowed},):", "    pass  # rejected cleanly"]
        else:
            lines = body
    if case["mocks"]:
        patches = ", ".join(patch_expression(m) for m in case["mocks"])
        lines = [f"with {patches}:", *[f"    {l}" for l in lines]]
    return lines


HEADER = '''"""Generated by AI Test Case Generator. Framework: {framework}."""
import asyncio
import itertools
import math
import sys
from unittest import mock
{extra}
# External modules are replaced with mocks while the code under test is imported.
EXTERNAL_MODULES = {external!r}
with mock.patch.dict(sys.modules, {{name: mock.MagicMock(name=name) for name in EXTERNAL_MODULES}}):
    import module_under_test as mut


async def collect_async(generator):
    return [item async for item in generator][:100]
'''


def render(cases, external, framework="pytest"):
    unittest_style = framework == "unittest"
    code = HEADER.format(framework=framework, external=external,
                         extra="import unittest\n" if unittest_style else "import pytest\n")
    if unittest_style:
        code += "\n\nclass GeneratedTests(unittest.TestCase):\n"
    for case in cases:
        indent = "    " if unittest_style else ""
        argument = "self" if unittest_style else ""
        note = f"{case['category']}: {case['description']} ({case['reason']})"
        block = [f"def {case['id']}({argument}):", f"    # {' '.join(note.split())}"]
        for line in _case_body(case):
            if unittest_style:
                line = line.replace("RAISES(", "self.assertRaises(")
                line = re.sub(r"^(\s*)EQUAL\(", r"\1self.assertEqual(", line)
                line = re.sub(r"^(\s*)TRUE\(", r"\1self.assertTrue(", line)
            else:
                line = line.replace("RAISES(", "pytest.raises(")
                line = re.sub(r"^(\s*)EQUAL\(result, (.*)\)$", r"\1assert result == \2", line)
                line = re.sub(r"^(\s*)TRUE\((.*)\)$", r"\1assert \2", line)
            block.append("    " + line)
        code += ("\n" if unittest_style else "\n\n") + "\n".join(indent + l for l in block) + "\n"
    if unittest_style:
        code += '\n\nif __name__ == "__main__":\n    unittest.main()\n'
    return code


def generate_tests(parsed, framework="pytest"):
    """Return test cases, test data and the rendered test file."""
    if framework not in ("pytest", "unittest"):
        raise ValueError("framework must be 'pytest' or 'unittest'")
    classes = {c["name"]: c for c in parsed["classes"]}
    cases, datasets, skipped = [], {}, []
    for info in parsed["functions"]:
        name = info["name"]
        if name.startswith("_") or any(d.endswith((".setter", ".deleter")) for d in info["decorators"]):
            skipped.append({"function": info["qualname"], "reason": "private, special or setter method"})
            continue
        analysis = analyze_function(info)
        class_parameters = []
        if info["class_name"]:
            cls = classes[info["class_name"]]
            if any("ABC" in b or "Enum" in b for b in cls["bases"]):
                skipped.append({"function": info["qualname"], "reason": "abstract class or enum"})
                continue
            init_node = next((f["node"] for f in parsed["functions"]
                              if f["qualname"] == f"{cls['name']}.__init__"), info["node"])
            for p in cls["init_parameters"]:
                kind = infer_type(init_node, p)[0]
                class_parameters.append(
                    {**p, "type": kind, "value": boundary.normal_values({**p, "type": kind})[0]})
        builder = _FunctionTests(info, analysis, parsed, class_parameters)
        for number, case in enumerate(builder.generate(), 1):
            slug = re.sub(r"\W", "_", info["qualname"])
            case.update(id=f"test_{slug}_{number:02d}", function=info["qualname"])
            cases.append(case)
        datasets[info["qualname"]] = [boundary.build_dataset(info["node"], p)
                                      for p in analysis["parameters"]]
    external = external_modules(parsed["imports"])
    return {"cases": cases, "datasets": datasets, "skipped": skipped,
            "framework": framework, "code": render(cases, external, framework)}
