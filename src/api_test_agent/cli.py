"""Command-line interface for the pipeline: import -> infer -> generate -> run (-> mutate).

Each stage reads the file the previous stage wrote, so every step can be inspected.
"""

import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from api_test_agent.generate import DEFAULT_MAX_LATENCY_MS, generate_suite, write_suite
from api_test_agent.har import load_exchanges, load_har, save_exchanges
from api_test_agent.infer import infer_model, load_model, save_model
from api_test_agent.mutate import measure_kill_rate, render_kill_table
from api_test_agent.runner import render_report, run_suite
from demo_api.faults import FAULTS, parse_faults

DEMO_APP = "demo_api.app:app"
DEMO_DEPENDENCIES = ("fastapi", "uvicorn")
"""What the demo API needs to run; they come with the ``demo`` extra."""

app = typer.Typer(
    help="Turn recorded API traffic into a pytest regression suite, then check what it catches.",
    no_args_is_help=True,
    add_completion=False,
)

InputFile = Annotated[Path, typer.Argument(exists=True, dir_okay=False)]
SuiteDir = Annotated[Path, typer.Argument(exists=True, file_okay=False)]
Output = Annotated[Path, typer.Option("--out", "-o", help="Where to write the result.")]
ReportFile = Annotated[Path, typer.Option(help="Where to write the Markdown report.")]


@app.command("import")
def import_har(
    har_file: InputFile,
    out: Output = Path("build/exchanges.json"),
    origin: Annotated[
        str | None,
        typer.Option(help="Keep only calls to this server, e.g. https://api.example.com"),
    ] = None,
) -> None:
    """Import the JSON API calls recorded in a HAR file."""
    with _user_errors():
        result = load_har(har_file, origin)
        save_exchanges(result.exchanges, out)
    typer.echo(f"Imported {len(result.exchanges)} exchanges from {har_file} into {out}")
    for reason, count in sorted(result.skipped.items()):
        typer.echo(f"  skipped {count}: {reason}")


@app.command()
def infer(
    exchanges_file: InputFile,
    out: Output = Path("build/model.json"),
) -> None:
    """Infer endpoints, status codes and response schemas from imported exchanges."""
    with _user_errors():
        model = infer_model(load_exchanges(exchanges_file))
        save_model(model, out)
    shapes = sum(len(endpoint.responses) for endpoint in model.endpoints)
    typer.echo(f"Inferred {len(model.endpoints)} endpoints and {shapes} responses into {out}")
    for endpoint in model.endpoints:
        statuses = ", ".join(str(shape.status) for shape in endpoint.responses)
        typer.echo(f"  {endpoint.method:<6} {endpoint.path:<24} {statuses}")


@app.command()
def generate(
    model_file: InputFile,
    out: Output = Path("build/suite"),
    max_latency_ms: Annotated[
        int, typer.Option(min=1, help="Fail any call that takes longer than this.")
    ] = DEFAULT_MAX_LATENCY_MS,
) -> None:
    """Generate a pytest regression suite from an inferred model."""
    with _user_errors():
        files = generate_suite(load_model(model_file), max_latency_ms=max_latency_ms)
        write_suite(files, out)
    typer.echo(f"Wrote {len(files)} files to {out}: {', '.join(sorted(files))}")


@app.command()
def run(
    suite_dir: SuiteDir,
    base_url: Annotated[str, typer.Option(envvar="API_BASE_URL", help="The API under test.")],
    report: ReportFile = Path("build/report.md"),
) -> None:
    """Run a generated suite against a live API and write a Markdown report."""
    with _user_errors():
        result = run_suite(suite_dir, base_url)
        report.parent.mkdir(parents=True, exist_ok=True)
        markdown = render_report(result, suite_dir=suite_dir, base_url=base_url)
        report.write_text(markdown, encoding="utf-8")
    typer.echo(f"{result.summary()} against {base_url}. Report: {report}")
    if not result.ok:
        raise typer.Exit(1)


@app.command()
def mutate(
    suite_dir: SuiteDir,
    fault: Annotated[
        list[str] | None,
        typer.Option(help="A demo API fault to inject; repeat for several. Default: all."),
    ] = None,
) -> None:
    """Measure the suite's fault-detection (kill) rate against the demo API.

    The demo API is started once without faults, where the suite must pass, and
    then once per fault. A fault is killed when at least one test fails.
    """
    missing = [name for name in DEMO_DEPENDENCIES if importlib.util.find_spec(name) is None]
    if missing:
        _fail(
            f"the demo API needs {' and '.join(missing)}; "
            "install api-test-agent with its demo extra, e.g. pip install '.[demo]'"
        )
    with _user_errors():
        selected = parse_faults(",".join(fault)) if fault else FAULTS.keys()
        faults = {name: description for name, description in FAULTS.items() if name in selected}
        report = measure_kill_rate(suite_dir, DEMO_APP, faults)
    typer.echo(render_kill_table(report))


@contextmanager
def _user_errors() -> Iterator[None]:
    """Show expected problems (a malformed file, an app that won't start) without a traceback.

    typer.Exit is a RuntimeError as well, so it must not be raised inside this block.
    """
    try:
        yield
    except (OSError, RuntimeError, ValueError) as error:
        _fail(str(error))


def _fail(message: str) -> NoReturn:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)
