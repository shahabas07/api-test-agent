from pathlib import Path

from api_test_agent.runner import CaseResult, SuiteResult, parse_junit, render_report

JUNIT_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4">
  <testcase classname="test_orders" name="test_get_orders_returns_200" time="0.01"/>
  <testcase classname="test_orders" name="test_post_orders_returns_201" time="0.01">
    <failure message="assert 200 == 201">full traceback</failure>
  </testcase>
  <testcase classname="test_orders" name="test_get_orders_by_id_returns_200[/orders/1]">
    <error message="failed on setup with &quot;Exit: no API&quot;">traceback</error>
  </testcase>
  <testcase classname="test_products" name="test_get_products_returns_200">
    <skipped message="not today"/>
  </testcase>
</testsuite></testsuites>
"""


def test_junit_outcomes_are_read_per_test():
    result = parse_junit(JUNIT_XML)

    assert [(case.name, case.outcome) for case in result.cases] == [
        ("test_orders::test_get_orders_returns_200", "passed"),
        ("test_orders::test_post_orders_returns_201", "failed"),
        ("test_orders::test_get_orders_by_id_returns_200[/orders/1]", "failed"),
        ("test_products::test_get_products_returns_200", "skipped"),
    ]
    assert result.cases[1].message == "assert 200 == 201"
    assert result.summary() == "1 passed, 2 failed, 1 skipped"
    assert not result.ok


def test_a_run_without_tests_is_not_ok():
    assert not SuiteResult(cases=[]).ok


def test_the_report_lists_every_test_and_explains_failures():
    result = SuiteResult(
        cases=[
            CaseResult(name="test_orders::test_a", outcome="passed"),
            CaseResult(name="test_orders::test_b", outcome="failed", message="line one\nline two"),
        ]
    )

    report = render_report(result, suite_dir=Path("build/suite"), base_url="http://api.test")

    assert "- Result: **1 passed, 1 failed**" in report
    assert "| `test_orders::test_a` | passed |" in report
    assert "### `test_orders::test_b`\n\n```text\nline one\nline two\n```" in report
