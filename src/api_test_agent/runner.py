"""Run a generated suite with pytest and report the results.

The suite runs in a separate pytest process, exactly as a user or a CI job would
run it. Results are read from pytest's JUnit XML output, a stable format, rather
than from its console output.
"""

import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from pydantic import BaseModel

Outcome = Literal["passed", "failed", "skipped"]


class CaseResult(BaseModel):
    name: str
    outcome: Outcome
    message: str = ""


class SuiteResult(BaseModel):
    cases: list[CaseResult]

    @property
    def passed(self) -> int:
        return sum(case.outcome == "passed" for case in self.cases)

    @property
    def failed(self) -> int:
        return sum(case.outcome == "failed" for case in self.cases)

    @property
    def ok(self) -> bool:
        """True when at least one test ran and none failed."""
        return self.passed > 0 and self.failed == 0

    def summary(self) -> str:
        skipped = len(self.cases) - self.passed - self.failed
        text = f"{self.passed} passed, {self.failed} failed"
        return f"{text}, {skipped} skipped" if skipped else text


def run_suite(suite_dir: Path, base_url: str, *, quiet: bool = False) -> SuiteResult:
    """Run the suite in ``suite_dir`` against ``base_url``.

    pytest's own output is shown unless ``quiet`` is set.
    """
    with tempfile.TemporaryDirectory() as tmp:
        junit_xml = Path(tmp) / "junit.xml"
        command = [
            sys.executable,
            "-m",
            "pytest",
            str(suite_dir),
            f"--junitxml={junit_xml}",
            "-p",
            "no:cacheprovider",
            "-q",
        ]
        env = {**os.environ, "API_BASE_URL": base_url}
        completed = subprocess.run(command, env=env, capture_output=quiet, text=True, check=False)
        if not junit_xml.exists():
            output = f"\n{completed.stdout}{completed.stderr}" if quiet else ""
            raise RuntimeError(
                f"pytest exited with code {completed.returncode} without results{output}"
            )
        return parse_junit(junit_xml.read_text(encoding="utf-8"))


def parse_junit(xml_text: str) -> SuiteResult:
    """Read per-test outcomes from a pytest JUnit XML report."""
    cases = []
    for case in ElementTree.fromstring(xml_text).iter("testcase"):
        name = "::".join(part for part in (case.get("classname"), case.get("name")) if part)
        problem = next((child for child in case if child.tag in ("failure", "error")), None)
        skipped = case.find("skipped")
        outcome: Outcome
        if problem is not None:
            outcome, message = "failed", problem.get("message", "")
        elif skipped is not None:
            outcome, message = "skipped", skipped.get("message", "")
        else:
            outcome, message = "passed", ""
        cases.append(CaseResult(name=name, outcome=outcome, message=message))
    return SuiteResult(cases=cases)


def render_report(result: SuiteResult, *, suite_dir: Path, base_url: str) -> str:
    """A Markdown report: a summary, one row per test, then each failure in full."""
    lines = [
        "# API regression report",
        "",
        f"- Suite: `{suite_dir}`",
        f"- Target: {base_url}",
        f"- Run at: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"- Result: **{result.summary()}**",
        "",
        "| Test | Result |",
        "| --- | --- |",
        *(f"| `{case.name}` | {case.outcome} |" for case in result.cases),
    ]
    failures = [case for case in result.cases if case.outcome == "failed"]
    if failures:
        lines += ["", "## Failures"]
        for case in failures:
            lines += ["", f"### `{case.name}`", "", "```text", case.message, "```"]
    return "\n".join(lines) + "\n"
