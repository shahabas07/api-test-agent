"""The whole pipeline against the real demo API: recorded traffic in, a working suite out."""

from api_test_agent.cli import DEMO_APP
from api_test_agent.generate import generate_suite
from api_test_agent.har import load_har
from api_test_agent.infer import infer_model
from api_test_agent.mutate import serve_app
from api_test_agent.runner import run_suite


def test_the_suite_passes_against_the_api_it_was_recorded_from(example_suite, demo_api_url):
    result = run_suite(example_suite, demo_api_url, quiet=True)

    assert result.ok, result.cases
    assert result.passed == 13


def test_the_suite_fails_when_the_api_regresses(example_suite):
    with serve_app(DEMO_APP, env={"FAULTS": "missing_field"}) as base_url:
        result = run_suite(example_suite, base_url, quiet=True)

    failures = {case.name: case.message for case in result.cases if case.outcome == "failed"}
    assert len(failures) == 5
    assert all(name.startswith("test_api_orders::") for name in failures)
    message = failures["test_api_orders::test_get_orders_returns_200"]
    assert "$[0]: 'created_at' is a required property" in message


def test_the_committed_example_suite_is_up_to_date(example_har):
    """examples/suite is the generated output shown in the README. If this fails, rebuild it:

    uv run api-test-agent import examples/shop.har
    uv run api-test-agent infer build/exchanges.json
    uv run api-test-agent generate build/model.json --out examples/suite
    """
    expected = generate_suite(infer_model(load_har(example_har).exchanges))
    suite_dir = example_har.parent / "suite"
    committed = {
        path.name: path.read_text(encoding="utf-8")
        for path in suite_dir.iterdir()
        if path.suffix in {".py", ".json", ".ini"}  # not .DS_Store, __pycache__ and the like
    }

    assert committed == expected
