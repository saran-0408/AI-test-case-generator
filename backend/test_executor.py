"""Execute generated tests in an isolated sandbox.

Modes (environment variable SANDBOX_MODE):
  docker  - throw-away container: no network, read-only, limited CPU/memory.
  local   - separate restricted Python process (weaker; must be chosen on purpose).
  auto    - docker if the daemon and image are ready, otherwise execution is off.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from .code_parser import validate_source
from .safety import check_safety

IMAGE = "ai-testgen-sandbox"
TIMEOUT_SECONDS = 60
RUNNER = Path(__file__).with_name("sandbox_runner.py")


class SandboxError(RuntimeError):
    """Execution is not possible or not allowed."""


def docker_ready():
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "image", "inspect", IMAGE],
                              capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def sandbox_mode():
    """Return 'docker', 'local' or 'disabled'."""
    wanted = os.environ.get("SANDBOX_MODE", "auto").lower()
    if wanted == "local":
        return "local"
    return "docker" if docker_ready() else "disabled"


def _docker_command(work, framework, name):
    command = ["docker", "run", "--rm", "--name", name, "--network", "none",
               "--read-only", "--tmpfs", "/tmp:size=32m", "--memory", "512m",
               "--cpus", "1", "--pids-limit", "64", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges",
               "-v", f"{work}:/work", "-v", f"{RUNNER}:/runner/sandbox_runner.py:ro"]
    if hasattr(os, "getuid"):
        uid = os.getuid() or 65534
        command += ["--user", f"{uid}:{os.getgid() or 65534}"]
    return command + [IMAGE, "python", "-B", "/runner/sandbox_runner.py", framework, "/work"]


def _clean_environment(work):
    """Pass no secrets from the host environment to the test process."""
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ}
    env.update(HOME=work, TMPDIR=work, TEMP=work, TMP=work, PYTHONIOENCODING="utf-8",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONHASHSEED="0")
    return env


def _run(work, framework, mode):
    name = f"testgen-{uuid.uuid4().hex[:12]}"
    if mode == "docker":
        os.chmod(work, 0o777)
        command, env = _docker_command(work, framework, name), None
    else:
        command = [sys.executable, "-B", str(RUNNER), framework, work]
        env = _clean_environment(work)
    # output goes to DEVNULL so a noisy program cannot exhaust server memory
    process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    try:
        process.wait(timeout=TIMEOUT_SECONDS)
        return False
    except subprocess.TimeoutExpired:
        if mode == "docker":
            subprocess.run(["docker", "kill", name], capture_output=True)
        process.kill()
        process.wait()
        return True


def execute_tests(source, generated):
    """Run the generated tests against the source and return one result per case."""
    tree = validate_source(source)
    problems = check_safety(tree)
    if problems:
        raise SandboxError("Execution blocked by the safety check:\n" + "\n".join(problems[:15]))
    mode = sandbox_mode()
    if mode == "disabled":
        raise SandboxError(
            "No sandbox is available. Start Docker and run "
            "'docker build -t ai-testgen-sandbox sandbox/', or restart with "
            "'python app.py --local-sandbox' (weaker isolation, trusted code only).")
    if not generated["cases"]:
        raise SandboxError("There are no test cases to run.")

    with tempfile.TemporaryDirectory(prefix="testgen_", ignore_cleanup_errors=True) as folder:
        work = os.path.realpath(folder)
        Path(work, "module_under_test.py").write_text(source, encoding="utf-8")
        Path(work, "test_generated.py").write_text(generated["code"], encoding="utf-8")
        timed_out = _run(work, generated["framework"], mode)
        log = Path(work, "results.jsonl")
        records = []
        if log.exists() and log.stat().st_size < 5_000_000:
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    by_id = {r["id"]: r for r in records if r.get("id")}
    problems = [r["error"] for r in records if r.get("status") == "error"]
    if timed_out:
        missing = f"Not finished: the run exceeded {TIMEOUT_SECONDS} seconds."
    elif problems:
        missing = "Test file could not be loaded: " + problems[0]
    else:
        missing = "No result: the sandbox process stopped early (for example, out of memory)."
    results = []
    for case in generated["cases"]:
        record = by_id.get(case["id"])
        status = record["status"] if record else "error"
        results.append({
            "id": case["id"], "function": case["function"], "category": case["category"],
            "polarity": case["polarity"], "description": case["description"],
            "call": case["call"], "status": status if status in ("passed", "failed") else "error",
            "error": record.get("error", "") if record else missing,
            "duration": record.get("duration", 0) if record else 0,
        })
    return {"results": results, "mode": mode, "timed_out": timed_out}
