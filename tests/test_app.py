"""Tests for the generator itself.  Run:  python -m pytest tests"""
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402
from backend.code_parser import CodeError, parse_code  # noqa: E402
from backend.function_analyzer import analyze_function  # noqa: E402
from backend.safety import check_safety  # noqa: E402
from backend.test_executor import SandboxError, execute_tests  # noqa: E402
from backend.test_generator import generate_tests  # noqa: E402
from backend.type_model import predict_type  # noqa: E402

CALCULATOR = (ROOT / "samples" / "calculator.py").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def local_sandbox(monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "local")


def run(source, framework="pytest"):
    return execute_tests(source, generate_tests(parse_code(source), framework))["results"]


@pytest.mark.parametrize("source,name", [("", "a.py"), ("def f(:", "a.py"), ("x=1", "a.txt")])
def test_invalid_code_is_rejected(source, name):
    with pytest.raises(CodeError):
        parse_code(source, name)


def test_parser_and_analysis():
    parsed = parse_code(CALCULATOR)
    assert [f["name"] for f in parsed["functions"]] == ["add", "divide", "average", "discount"]
    discount = analyze_function(parsed["functions"][3])
    assert discount["signature"] == "def discount(price: float, percent: float) -> float"
    assert discount["raises"] == ["ValueError"]
    assert len(discount["guards"]) == 2 and len(discount["paths"]) == 3


def test_ml_type_prediction():
    assert predict_type("user_email")[0] == "str"
    assert predict_type("item_count")[0] == "int"


@pytest.mark.parametrize("framework", ["pytest", "unittest"])
def test_execution_finds_planted_bugs(framework):
    results = run(CALCULATOR, framework)
    failed = {(r["function"], r["description"]) for r in results if r["status"] == "failed"}
    assert ("divide", "b: zero value") in failed
    assert ("average", "numbers: empty list") in failed
    assert not any(r["status"] == "error" for r in results)
    assert all(r["status"] == "passed" for r in results if r["function"] == "discount"
               and r["category"] != "invalid")


@pytest.mark.parametrize("sample", ["string_tools.py", "external_services.py"])
@pytest.mark.parametrize("framework", ["pytest", "unittest"])
def test_samples_run(sample, framework):
    results = run((ROOT / "samples" / sample).read_text(encoding="utf-8"), framework)
    assert results and not any(r["status"] == "error" for r in results)
    assert all(r["status"] == "passed" for r in results if r["category"] in ("normal", "mock"))


def test_async_and_generator_functions():
    source = ("import asyncio\nasync def double(n: int) -> int:\n    return n * 2\n"
              "def count(n: int):\n    for i in range(n):\n        yield i\n")
    results = run(source)
    assert all(r["status"] == "passed" for r in results if r["category"] == "normal"), results


@pytest.mark.parametrize("code", [
    "x = eval('1')", "y = ().__class__.__bases__", "import random\nrandom._os.system('ls')",
    "from random import _os", "import typing\ntyping.sys.exit()",
    "x = getattr(1, 'real')", "import logging.config",
    "from logging.config import dictConfig", "x = '{0.__class__}'",
])
def test_safety_check_blocks_escapes(code):
    assert check_safety(parse_code(code)["tree"])


def test_unsafe_code_is_not_executed():
    with pytest.raises(SandboxError):
        run("def f():\n    return ().__class__\n")


def test_runtime_guard_blocks_files_and_dependencies_are_mocked(tmp_path):
    target = tmp_path / "owned.txt"
    # 'os' is replaced by a mock, so nothing reaches the real file system
    run(f"import os\nos.remove({str(target)!r})\ndef f():\n    return os.system('echo hi')\n")
    target.write_text("safe")
    run(f"import os\nos.remove({str(target)!r})\ndef f():\n    return 1\n")
    assert target.read_text() == "safe"


def test_infinite_loop_is_stopped(monkeypatch):
    monkeypatch.setattr("backend.test_executor.TIMEOUT_SECONDS", 8)
    results = run("def spin():\n    while True:\n        pass\n")
    assert results[0]["status"] != "passed"


def test_disabled_without_sandbox(monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "auto")
    monkeypatch.setattr("backend.test_executor.docker_ready", lambda: False)
    with pytest.raises(SandboxError):
        run(CALCULATOR)


def test_full_web_workflow(tmp_path):
    client = create_app(tmp_path).test_client()
    upload = client.post("/api/upload", data={"file": (io.BytesIO(CALCULATOR.encode()), "calc.py")})
    assert upload.status_code == 200
    project = upload.get_json()["id"]
    assert client.get(f"/api/analyze/{project}").status_code == 200
    assert client.post("/api/generate", json={"id": project}).get_json()["cases"]
    report = client.post("/api/execute", json={"id": project}).get_json()
    assert report["total"] == report["passed"] + report["failed"] + report["errors"]
    for fmt in ("html", "json", "csv"):
        assert client.get(f"/api/report/{report['id']}/{fmt}").status_code == 200
    assert client.get("/api/status").get_json()["history"]
    for page in ("/", "/dashboard.html", "/style.css", "/script.js"):
        assert client.get(page).status_code == 200


def test_web_errors(tmp_path):
    client = create_app(tmp_path).test_client()
    assert client.post("/api/upload", data={"file": (io.BytesIO(b"x"), "a.txt")}).status_code == 400
    assert client.post("/api/upload", json={"code": "def ("}).status_code == 400
    assert client.get("/api/analyze/..%2Fetc").status_code in (400, 404)
    assert client.post("/api/upload", json={"code": "x=1"},
                       headers={"Origin": "http://evil.example"}).status_code == 403
