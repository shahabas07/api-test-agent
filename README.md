# api-test-agent

Turn recorded API traffic into a pytest regression suite, then prove the suite catches injected faults.

So far this repository contains `demo_api/`, a small shop API with switchable faults that the
tool will be tested against.

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
```
