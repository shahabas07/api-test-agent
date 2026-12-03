import pytest
from typer.testing import CliRunner

from api_test_agent.cli import DEMO_APP, app
from api_test_agent.mutate import (
    BaselineFailedError,
    FaultResult,
    MutationReport,
    measure_kill_rate,
    render_kill_table,
    serve_app,
)
from demo_api.faults import FAULTS


def test_a_fault_is_killed_when_a_test_fails_and_survives_otherwise(example_suite):
    faults = {name: FAULTS[name] for name in ("missing_field", "wrong_total")}

    report = measure_kill_rate(example_suite, DEMO_APP, faults)

    assert report.tests == 13
    assert [(result.fault, result.killed) for result in report.results] == [
        ("missing_field", True),
        ("wrong_total", False),
    ]
    assert "test_orders::test_get_orders_returns_200" in report.results[0].failed_tests
    assert report.kill_rate == 0.5


def test_no_kill_rate_is_measured_when_the_baseline_fails(example_suite):
    module = example_suite / "test_orders.py"
    module.write_text(module.read_text().replace("== 201", "== 299"))

    with pytest.raises(BaselineFailedError, match="1 failed"):
        measure_kill_rate(example_suite, DEMO_APP, {"missing_field": FAULTS["missing_field"]})


def test_an_app_that_cannot_start_is_reported_with_its_output():
    with (
        pytest.raises(RuntimeError, match="unknown fault"),
        serve_app(DEMO_APP, env={"FAULTS": "no_such_fault"}),
    ):
        pass


def test_the_kill_table_shows_survivors_and_the_rate():
    report = MutationReport(
        tests=13,
        results=[
            FaultResult(fault="wrong_status", description="says 200", failed_tests=["t1"]),
            FaultResult(fault="wrong_total", description="bad sum", failed_tests=[]),
        ],
    )

    assert render_kill_table(report).splitlines() == [
        "Baseline without faults: all 13 tests passed",
        "",
        "Fault         Result    Failing tests  What the fault does",
        "wrong_status  killed    1 of 13        says 200",
        "wrong_total   SURVIVED  0 of 13        bad sum",
        "",
        "Kill rate: 1/2 faults detected (50%)",
    ]


def test_the_mutate_command_prints_the_kill_table(example_suite):
    result = CliRunner().invoke(app, ["mutate", str(example_suite), "--fault", "wrong_status"])

    assert result.exit_code == 0, result.output
    rows = [" ".join(line.split()) for line in result.output.splitlines()]
    assert "wrong_status killed 1 of 13 POST /orders answers 200 instead of 201" in rows
    assert "Kill rate: 1/1 faults detected (100%)" in rows


def test_the_mutate_command_rejects_unknown_faults(example_suite):
    result = CliRunner().invoke(app, ["mutate", str(example_suite), "--fault", "typo"])

    assert result.exit_code == 1
    assert "unknown fault(s): typo" in result.output
