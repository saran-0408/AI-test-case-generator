"""Runs INSIDE the sandbox: executes the generated tests and logs each result.

Usage: python sandbox_runner.py <pytest|unittest> <work_dir>
Results are appended to <work_dir>/results.jsonl, one JSON object per line.
"""
import json
import os
import signal
import sys
import sysconfig
import tempfile
import time

FRAMEWORK, WORK = sys.argv[1], os.path.realpath(sys.argv[2])
PER_TEST_SECONDS = 3
MEMORY_BYTES = 512 * 1024 * 1024


def limit_resources():
    try:
        import resource  # not available on Windows
    except ImportError:
        return
    for name, value in (("RLIMIT_CPU", 40), ("RLIMIT_AS", MEMORY_BYTES),
                        ("RLIMIT_FSIZE", 5 * 1024 * 1024), ("RLIMIT_CORE", 0)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError, AttributeError):
            pass


def install_guard():
    """Audit hook that blocks processes, network and file access outside WORK."""
    readable = {WORK, os.path.dirname(os.path.realpath(__file__))}
    for path in (sys.prefix, sys.base_prefix, *sysconfig.get_paths().values()):
        readable.add(os.path.realpath(path))
    blocked = ("subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn",
               "os.fork", "os.forkpty", "os.kill", "os.killpg", "os.startfile",
               "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto",
               "socket.gethost", "ctypes.", "winreg.", "webbrowser.", "shutil.rmtree",
               "os.chmod", "os.chown", "os.link", "os.symlink")
    changing = ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate")

    def inside(path, roots):
        real = os.path.realpath(os.fsdecode(path))
        return any(real == r or real.startswith(r + os.sep) for r in roots)

    def hook(event, args):
        # asyncio on Windows needs a loopback socket pair for its event loop
        if os.name == "nt" and event in ("socket.bind", "socket.connect") \
                and isinstance(args[1], tuple) and args[1][0] in ("127.0.0.1", "::1"):
            return
        if event.startswith(blocked):
            raise PermissionError(f"Sandbox blocked: {event}")
        if event == "open" and isinstance(args[0], (str, bytes)):
            mode, flags = args[1], args[2] or 0
            writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)) or \
                any(c in str(mode or "") for c in "wax+")
            if os.fsdecode(args[0]) == os.devnull:
                return
            if not inside(args[0], {WORK} if writing else readable):
                raise PermissionError(f"Sandbox blocked file access: {os.fsdecode(args[0])}")
        elif event in changing and isinstance(args[0], (str, bytes)):
            if not inside(args[0], {WORK}):
                raise PermissionError(f"Sandbox blocked: {event}")

    sys.addaudithook(hook)


class Log:
    def __init__(self):
        self.handle = open(os.path.join(WORK, "results.jsonl"), "a", encoding="utf-8")

    def write(self, **record):
        self.handle.write(json.dumps(record) + "\n")
        self.handle.flush()


class TestTimeout(BaseException):
    pass


def _alarm(signum, frame):
    raise TestTimeout(f"Test took longer than {PER_TEST_SECONDS} seconds")


def start_timer():
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, PER_TEST_SECONDS)


def stop_timer():
    if hasattr(signal, "SIGALRM"):
        signal.setitimer(signal.ITIMER_REAL, 0)


def run_pytest(log):
    import pytest

    class Collector:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            start_timer()
            try:
                yield
            finally:
                stop_timer()

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_makereport(self, item, call):
            report = (yield).get_result()
            if report.when == "call" or report.failed:
                error = ""
                if report.failed and call.excinfo:
                    error = f"{call.excinfo.typename}: {call.excinfo.value}"[:600]
                log.write(id=item.name, status="passed" if report.passed else "failed",
                          error=error, duration=round(report.duration, 4))

        def pytest_collectreport(self, report):
            if report.failed:
                log.write(id=None, status="error", error=str(report.longrepr)[-1500:])

    pytest.main(["-q", "-p", "no:cacheprovider", "--rootdir", WORK, "-c", os.devnull,
                 "--capture=sys", os.path.join(WORK, "test_generated.py")],
                plugins=[Collector()])


def run_unittest(log):
    import contextlib
    import io
    import unittest

    class Result(unittest.TestResult):
        def startTest(self, test):
            super().startTest(test)
            self.began = time.perf_counter()
            start_timer()

        def stopTest(self, test):
            stop_timer()
            super().stopTest(test)

        def record(self, test, status, err=None):
            error = f"{err[0].__name__}: {err[1]}"[:600] if err else ""
            log.write(id=getattr(test, "_testMethodName", None), status=status, error=error,
                      duration=round(time.perf_counter() - getattr(self, "began", 0), 4))

        def addSuccess(self, test):
            self.record(test, "passed")

        def addFailure(self, test, err):
            self.record(test, "failed", err)

        addError = addFailure

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            suite = unittest.defaultTestLoader.loadTestsFromName("test_generated")
            suite.run(Result())
    except BaseException as exc:
        log.write(id=None, status="error", error=f"{type(exc).__name__}: {exc}"[:1500])


def main():
    os.chdir(WORK)
    sys.path.insert(0, WORK)
    sys.dont_write_bytecode = True
    tempfile.tempdir = WORK
    sys.setrecursionlimit(1000)
    log = Log()
    # import test tools before the guard is active
    import asyncio, unittest  # noqa: F401,E401
    import pytest  # noqa: F401
    limit_resources()
    install_guard()
    (run_unittest if FRAMEWORK == "unittest" else run_pytest)(log)
    log.write(id=None, status="done", error="")


if __name__ == "__main__":
    main()
