"""Measure how many injected faults a generated suite detects: its kill rate.

This is mutation testing at the HTTP boundary. Instead of mutating source code,
the app under test is started once per fault, and a fault counts as "killed"
when at least one test fails. The suite must first pass against the app without
faults; otherwise a failure could not be blamed on the fault.
"""

import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from pydantic import BaseModel

from api_test_agent.runner import run_suite

STARTUP_TIMEOUT_SECONDS = 15


class FaultResult(BaseModel):
    fault: str
    description: str
    failed_tests: list[str]

    @property
    def killed(self) -> bool:
        return bool(self.failed_tests)


class MutationReport(BaseModel):
    tests: int
    """How many tests passed against the app without faults."""
    results: list[FaultResult]

    @property
    def killed(self) -> int:
        return sum(result.killed for result in self.results)

    @property
    def kill_rate(self) -> float:
        return self.killed / len(self.results) if self.results else 0.0


class BaselineFailedError(RuntimeError):
    """The suite fails against the app without faults, so a kill rate would mean nothing."""


def measure_kill_rate(
    suite_dir: Path, app: str, faults: Mapping[str, str], *, fault_variable: str = "FAULTS"
) -> MutationReport:
    """Run the suite against ``app`` once without faults, then once per fault.

    ``faults`` maps each fault name to a description. A fault is switched on by
    starting the app with ``fault_variable`` set to its name.
    """
    if not faults:
        raise ValueError("choose at least one fault to inject")
    # The baseline sets the variable too, so a value left in the shell cannot leak in.
    with serve_app(app, env={fault_variable: ""}) as base_url:
        baseline = run_suite(suite_dir, base_url, quiet=True)
    if not baseline.ok:
        raise BaselineFailedError(
            f"the suite must pass against the app without faults first ({baseline.summary()})"
        )

    results = []
    for fault, description in faults.items():
        with serve_app(app, env={fault_variable: fault}) as base_url:
            outcome = run_suite(suite_dir, base_url, quiet=True)
        failed = [case.name for case in outcome.cases if case.outcome == "failed"]
        results.append(FaultResult(fault=fault, description=description, failed_tests=failed))
    return MutationReport(tests=baseline.passed, results=results)


@contextmanager
def serve_app(app: str, env: Mapping[str, str] | None = None) -> Iterator[str]:
    """Serve an ASGI app such as ``demo_api.app:app`` on a free local port and yield its URL.

    The app runs in its own uvicorn process, like a real deployment, so each
    start gets fresh state and its own environment variables.
    """
    port = _free_port()
    command = [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port)]
    with tempfile.TemporaryFile() as log:
        server = subprocess.Popen(
            [*command, "--log-level", "warning"],
            env={**os.environ, **(env or {})},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_until_listening(port, server, log)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def render_kill_table(report: MutationReport) -> str:
    """A plain-text table with one row per fault, followed by the overall kill rate."""
    header = ("Fault", "Result", "Failing tests", "What the fault does")
    rows = [
        (
            result.fault,
            "killed" if result.killed else "SURVIVED",
            f"{len(result.failed_tests)} of {report.tests}",
            result.description,
        )
        for result in report.results
    ]
    widths = [max(len(row[column]) for row in (header, *rows)) for column in range(3)]
    lines = [f"Baseline without faults: all {report.tests} tests passed", ""]
    for row in (header, *rows):
        cells = [cell.ljust(width) for cell, width in zip(row[:3], widths, strict=True)]
        lines.append("  ".join([*cells, row[3]]))
    total = len(report.results)
    lines += ["", f"Kill rate: {report.killed}/{total} faults detected ({report.kill_rate:.0%})"]
    return "\n".join(lines)


def _free_port() -> int:
    # The port is free now but is only taken when uvicorn starts, so in rare cases
    # another process gets it first. uvicorn then exits with "address already in
    # use", which _wait_until_listening reports.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until_listening(port: int, server: subprocess.Popen[bytes], log: IO[bytes]) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            log.seek(0)
            output = "\n".join(log.read().decode(errors="replace").splitlines()[-20:])
            raise RuntimeError(
                f"the app exited while starting (code {server.returncode}):\n{output}"
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"the app did not start within {STARTUP_TIMEOUT_SECONDS} seconds")
