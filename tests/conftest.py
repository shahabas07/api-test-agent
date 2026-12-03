from collections.abc import Iterator
from pathlib import Path

import pytest

from api_test_agent.cli import DEMO_APP
from api_test_agent.generate import generate_suite, write_suite
from api_test_agent.har import load_har
from api_test_agent.infer import infer_model
from api_test_agent.mutate import serve_app


@pytest.fixture
def example_har() -> Path:
    """The HAR recorded from the demo API by examples/record_demo.py."""
    return Path(__file__).parents[1] / "examples" / "shop.har"


@pytest.fixture
def example_suite(tmp_path, example_har) -> Path:
    """A suite generated from the example HAR."""
    suite = tmp_path / "suite"
    write_suite(generate_suite(infer_model(load_har(example_har).exchanges)), suite)
    return suite


@pytest.fixture(scope="session")
def demo_api_url() -> Iterator[str]:
    """The base URL of a demo API without faults, shared by the whole test session."""
    with serve_app(DEMO_APP, env={"FAULTS": ""}) as base_url:
        yield base_url
