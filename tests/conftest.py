import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from api_test_agent.generate import generate_suite, write_suite
from api_test_agent.har import load_har
from api_test_agent.infer import infer_model

EXAMPLES_DIR = Path(__file__).parents[1] / "examples"


@pytest.fixture
def example_har() -> Path:
    """The HAR recorded from the demo API by examples/record_demo.py."""
    return EXAMPLES_DIR / "shop.har"


@pytest.fixture
def example_suite(tmp_path, example_har) -> Path:
    """A suite generated from the example HAR."""
    suite = tmp_path / "suite"
    write_suite(generate_suite(infer_model(load_har(example_har).exchanges)), suite)
    return suite


@contextmanager
def running_demo_api(faults: str = "") -> Iterator[str]:
    """Run the demo API in a subprocess on a free local port and yield its base URL."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [sys.executable, "-m", "uvicorn", "demo_api.app:app", "--port", str(port)]
    env = {**os.environ, "FAULTS": faults}
    server = subprocess.Popen([*command, "--log-level", "warning"], env=env)
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("the demo API did not start") from None
                time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture(scope="session")
def demo_api_url() -> Iterator[str]:
    """The base URL of a demo API without faults, shared by the whole test session."""
    with running_demo_api() as base_url:
        yield base_url


@pytest.fixture
def start_demo_api():
    """Start a demo API with faults: ``with start_demo_api("missing_field") as base_url: ...``."""
    return running_demo_api
