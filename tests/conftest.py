from pathlib import Path

import pytest

EXAMPLES_DIR = Path(__file__).parents[1] / "examples"


@pytest.fixture
def example_har() -> Path:
    """The HAR recorded from the demo API by examples/record_demo.py."""
    return EXAMPLES_DIR / "shop.har"
