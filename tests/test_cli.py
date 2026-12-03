import json

from typer.testing import CliRunner

from api_test_agent.cli import app

cli = CliRunner()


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
    assert (suite / "test_orders.py").is_file()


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


def test_run_needs_a_target(example_suite, monkeypatch):
    monkeypatch.delenv("API_BASE_URL", raising=False)

    result = cli.invoke(app, ["run", str(example_suite)])

    assert result.exit_code != 0
    assert "--base-url" in result.output
