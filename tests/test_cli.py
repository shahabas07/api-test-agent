import json
import re

from typer.testing import CliRunner

from api_test_agent.cli import DEMO_APP, app
from api_test_agent.mutate import serve_app

cli = CliRunner()

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Drop terminal styling: Typer forces coloured output on GitHub Actions."""
    return ANSI_ESCAPE.sub("", text)


def test_each_stage_writes_the_file_the_next_one_reads(tmp_path, example_har):
    exchanges = tmp_path / "exchanges.json"
    model = tmp_path / "model.json"
    suite = tmp_path / "suite"

    imported = cli.invoke(app, ["import", str(example_har), "--out", str(exchanges)])
    inferred = cli.invoke(app, ["infer", str(exchanges), "--out", str(model)])
    generated = cli.invoke(app, ["generate", str(model), "--out", str(suite)])

    assert imported.exit_code == 0, imported.output
    assert f"Imported 13 exchanges from {example_har}" in imported.output
    assert inferred.exit_code == 0, inferred.output
    assert "Inferred 5 endpoints and 8 responses" in inferred.output
    assert "GET    /orders/{id}" in inferred.output
    assert generated.exit_code == 0, generated.output
    assert (suite / "test_api_orders.py").is_file()


def test_import_can_keep_only_one_origin(tmp_path, example_har):
    out = tmp_path / "exchanges.json"

    result = cli.invoke(
        app, ["import", str(example_har), "--origin", "http://other.test", "--out", str(out)]
    )

    assert result.exit_code == 0, result.output
    assert "Imported 0 exchanges" in result.output
    assert "skipped 13: different origin" in result.output


def test_a_malformed_har_is_reported_without_a_traceback(tmp_path):
    har = tmp_path / "broken.har"
    har.write_text('{"log": {"entries": [')

    result = cli.invoke(app, ["import", str(har), "--out", str(tmp_path / "exchanges.json")])

    assert result.exit_code == 1
    assert result.output.startswith("Error: ")
    assert "Traceback" not in result.output


def test_generate_refuses_to_overwrite_hand_written_files(tmp_path, example_har):
    model = tmp_path / "model.json"
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text("# my own fixtures\n")
    cli.invoke(app, ["import", str(example_har), "--out", str(tmp_path / "exchanges.json")])
    cli.invoke(app, ["infer", str(tmp_path / "exchanges.json"), "--out", str(model)])

    result = cli.invoke(app, ["generate", str(model), "--out", str(suite)])

    assert result.exit_code == 1
    assert "did not generate: conftest.py" in result.output
    assert (suite / "conftest.py").read_text() == "# my own fixtures\n"


def test_infer_explains_why_it_cannot_continue(tmp_path):
    exchanges = tmp_path / "exchanges.json"
    exchanges.write_text(
        json.dumps(
            [
                {"method": "GET", "origin": origin, "path": "/", "status": 200}
                for origin in ("http://a.test", "http://b.test")
            ]
        )
    )

    result = cli.invoke(app, ["infer", str(exchanges), "--out", str(tmp_path / "model.json")])

    assert result.exit_code == 1
    assert "2 origins" in result.output


def test_run_writes_a_report_and_passes_against_the_recorded_api(
    tmp_path, example_suite, demo_api_url
):
    report = tmp_path / "report.md"

    result = cli.invoke(
        app, ["run", str(example_suite), "--base-url", demo_api_url, "--report", str(report)]
    )

    assert result.exit_code == 0, result.output
    assert f"13 passed, 0 failed against {demo_api_url}" in result.output
    assert "- Result: **13 passed, 0 failed**" in report.read_text()


def test_run_fails_when_the_api_has_regressed(tmp_path, example_suite):
    report = tmp_path / "report.md"

    with serve_app(DEMO_APP, env={"FAULTS": "missing_field"}) as base_url:
        result = cli.invoke(
            app, ["run", str(example_suite), "--base-url", base_url, "--report", str(report)]
        )

    assert result.exit_code == 1
    assert "8 passed, 5 failed" in result.output
    assert "'created_at' is a required property" in report.read_text()


def test_run_needs_a_target(example_suite, monkeypatch):
    monkeypatch.delenv("API_BASE_URL", raising=False)

    result = cli.invoke(app, ["run", str(example_suite)])

    assert result.exit_code != 0
    assert "--base-url" in plain(result.output)


def test_mutate_explains_how_to_install_the_demo_api(example_suite, monkeypatch):
    monkeypatch.setattr("api_test_agent.cli.DEMO_DEPENDENCIES", ("fastapi", "no_such_module"))

    result = cli.invoke(app, ["mutate", str(example_suite)])

    assert result.exit_code == 1
    assert "the demo API needs no_such_module" in result.output
    assert "demo extra" in result.output
