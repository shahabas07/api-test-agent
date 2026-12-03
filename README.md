# api-test-agent

[![CI](https://github.com/shahabas07/api-test-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/shahabas07/api-test-agent/actions/workflows/ci.yml)

Turn recorded API traffic into a pytest regression suite, then prove the suite catches bugs.

## Why

API testing is the most requested skill in QA and SDET job descriptions, and a lot of new test
code is now written by tools and AI assistants. Generated tests are cheap to produce and easy to
over-trust: a suite that never fails proves nothing. So this tool does not stop at generating
tests. It injects known faults into a running API and measures how many of them the generated
suite actually catches: its **fault-detection (kill) rate**.

## What it does today

1. **import**: reads a HAR file (exported by browser dev tools, Playwright, or proxies such as
   Charles, Fiddler and mitmproxy) and keeps the JSON API calls, optionally only those to one
   server (`--origin`). Headers, cookies and passwords in URLs are dropped. Query strings and
   request bodies are kept, because the tests replay them.
2. **infer**: groups calls by endpoint (`/orders/42` becomes `/orders/{id}`) and status code,
   and infers a JSON Schema for each response: types, required fields, and a few likely
   invariants (lists that were never empty, numbers that were never negative, strings that
   were never blank, and fields that kept taking one of a few word-like values, such as an
   order status).
3. **generate**: writes a standalone pytest suite with one readable test per endpoint and
   status code. Each test replays the recorded requests and checks the status code, the schema
   and a latency budget. It never overwrites a file it did not generate.
4. **run**: runs the suite against a live API and writes a Markdown report.
5. **mutate**: starts the bundled demo API once per injected fault and prints a kill-rate table.

## Quickstart

You need Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync

# In a second terminal, start the demo shop API:
uv run uvicorn demo_api.app:app --port 8000

# Turn the recorded traffic in examples/shop.har into a test suite:
uv run api-test-agent import examples/shop.har
uv run api-test-agent infer build/exchanges.json
uv run api-test-agent generate build/model.json

# Run it against the live API (also writes build/report.md):
uv run api-test-agent run build/suite --base-url http://127.0.0.1:8000

# Check what it catches: one run per injected fault (starts its own servers):
uv run api-test-agent mutate build/suite
```

Without uv, `pip install '.[demo]'` installs the CLI plus the demo API's dependencies (FastAPI
and uvicorn).

Output from a fresh clone:

```text
$ uv run api-test-agent import examples/shop.har
Imported 13 exchanges from examples/shop.har into build/exchanges.json

$ uv run api-test-agent infer build/exchanges.json
Inferred 5 endpoints and 8 responses into build/model.json
  GET    /orders                  200
  POST   /orders                  201, 422
  GET    /orders/{id}             200, 404
  GET    /products                200
  GET    /products/{id}           200, 404

$ uv run api-test-agent generate build/model.json
Wrote 5 files to build/suite: conftest.py, pytest.ini, schemas.json, test_api_orders.py, test_api_products.py

$ uv run api-test-agent run build/suite --base-url http://127.0.0.1:8000
.............                                                            [100%]
13 passed in 0.15s
13 passed, 0 failed against http://127.0.0.1:8000. Report: build/report.md
```

### What a generated test looks like

From [`examples/suite/test_api_orders.py`](examples/suite/test_api_orders.py), the committed
output for the example recording:

```python
@pytest.mark.parametrize("target", ["/orders/1", "/orders/2", "/orders/5"])
def test_get_orders_by_id_returns_200(client, assert_schema, target):
    """GET /orders/{id} answered 200 in 3 recorded calls."""
    response = client.get(target)

    assert response.status_code == 200
    assert_schema(response.json(), "GET /orders/{id} 200")
    assert response.elapsed.total_seconds() * 1000 < MAX_LATENCY_MS
```

The schemas live in [`examples/suite/schemas.json`](examples/suite/schemas.json). The suite needs
only pytest, httpx2 and jsonschema, so you can copy it into any repository and run it with
`API_BASE_URL=... pytest`. It never guesses its target, because replayed POSTs create data.

### What a caught regression looks like

The same suite against the demo API started with
`FAULTS=missing_field uv run uvicorn demo_api.app:app --port 8000` (output shortened where it
says `...`):

```text
$ uv run api-test-agent run build/suite --base-url http://127.0.0.1:8000
FF.FFF.......                                                            [100%]
=================================== FAILURES ===================================
_________________________ test_get_orders_returns_200 __________________________
response does not match the schema for GET /orders 200:
  $[0]: 'created_at' is a required property
  ...
_________________________ test_post_orders_returns_201 _________________________
response does not match the schema for POST /orders 201:
  $: 'created_at' is a required property
...
5 failed, 8 passed in 0.05s
8 passed, 5 failed against http://127.0.0.1:8000. Report: build/report.md
```

`run` exits with status 1, so a CI job fails, and `build/report.md` lists every failure.

### Does it catch bugs? The kill rate

```text
$ uv run api-test-agent mutate build/suite
Baseline without faults: all 13 tests passed

Fault           Result    Failing tests  What the fault does
wrong_status    killed    1 of 13        POST /orders answers 200 instead of 201
missing_field   killed    5 of 13        orders come back without created_at
wrong_type      killed    5 of 13        product prices come back as strings
bad_enum        killed    1 of 13        order status values are upper-cased
empty_list      killed    3 of 13        GET /products returns an empty list with 200
slow_response   killed    3 of 13        GET /products takes 1.5 seconds
wrong_total     SURVIVED  0 of 13        order totals leave out the last line item
ignored_filter  SURVIVED  0 of 13        GET /products ignores the category filter

Kill rate: 6/8 faults detected (75%)
```

The two survivors are the honest result. A wrong total or an ignored filter still returns
well-formed JSON, so checks on status, schema and simple value patterns cannot see them. Some
silent failures are already caught: `empty_list` returns 200 OK with no data and is killed,
because every recorded product list was non-empty. Closing the semantic gap is the next
milestone (see the roadmap).

A fault only counts if the suite first passes against the clean API, and every fault has a test
proving it really changes the API's behaviour, so "survived" means "not detected", never "not
injected". `tests/test_mutate.py` checks this exact table, so it cannot quietly drift from the
code.

## Architecture

```mermaid
flowchart LR
    har["HAR file<br/>browser, Playwright, proxy"] -->|import| exchanges["exchanges.json<br/>JSON API calls"]
    exchanges -->|infer| model["model.json<br/>endpoints, statuses, schemas"]
    model -->|generate| suite["pytest suite<br/>conftest.py, schemas.json, test_api_*.py"]
    suite -->|run| report["report.md"]
    suite -->|mutate| kills["kill-rate table"]
    demo["demo_api<br/>FAULTS=..."] -.->|"started per fault by mutate"| kills
```

Each stage writes a file the next one reads, so every step can be inspected and tested on its own.

| Path | What it does |
| --- | --- |
| `src/api_test_agent/har.py` | Parses HAR into a small pydantic `Exchange` model; skips and counts non-JSON traffic |
| `src/api_test_agent/infer.py` | Path templates, JSON Schema inference and the likely-invariant rules |
| `src/api_test_agent/generate.py` | Renders test cases (`CaseSpec`) into a standalone pytest suite with plain templates |
| `src/api_test_agent/runner.py` | Runs a suite in a fresh pytest process, reads JUnit XML, writes the Markdown report |
| `src/api_test_agent/mutate.py` | Serves an app once per fault and computes the kill rate |
| `src/api_test_agent/cli.py` | The Typer CLI |
| `demo_api/` | A FastAPI shop (products, orders) with eight switchable faults |
| `examples/` | The recorder script, the HAR it produced, and the suite generated from it |

## Limitations

- JSON APIs only; other traffic is skipped (and counted) on import.
- No authentication yet: headers and cookies are dropped on import on purpose, so APIs that
  need them cannot be replayed.
- Query strings and request bodies are replayed exactly as recorded. Check a recording for
  secrets (an API key in a URL, a password in a login request) before committing a suite
  generated from it.
- Replayed requests are real requests: a recorded POST creates data again on every run, so point
  `run` at a test environment, never at production.
- Requests are replayed independently. A recording where a later call depends on data created
  earlier (for example, fetching an order that was just created) is not supported yet.
- Only numeric and UUID path segments are recognised as IDs; slugs are not.
- Inferred rules are only as good as the recording: a field present in every recorded response
  becomes required.
- `mutate` currently works against the bundled demo API only.

## Roadmap

- [x] HAR import, schema and value-pattern inference, pytest generation, `run` with a Markdown report
- [x] `mutate`: kill-rate table against the demo API's injectable faults, printed in the terminal
- [ ] Fault-injection kill-rate report: save per-fault results to a report file and support
      faults in your own app, not just the demo
- [ ] Silent-failure detector: cross-field checks (such as a total that must equal the sum of its
      line items) and a scan of recorded traffic for suspicious 200 responses; the target is to
      kill `wrong_total` and `ignored_filter`
- [ ] Optional LLM-assisted edge-case generation via the Anthropic API, behind the existing
      `CaseSource` interface; the offline template generator stays the default
- [ ] HTML report
- [ ] GitHub Action

## Built with Claude Code, and how it's verified

This project was built with [Claude Code](https://claude.com/claude-code), Anthropic's agentic
coding tool, working as a pair programmer. AI-written code deserves the same scepticism as
AI-generated tests, so every claim in this README is backed by something you can run:

- Unit tests for every module, plus end-to-end tests that start the real demo API: the generated
  suite must pass against the clean API and fail when a field goes missing.
- A golden test keeps `examples/suite/` identical to what the generator produces today.
- Every demo fault has a probe test proving it changes the API's behaviour.
- `mutate` measures the kill rate, and the surviving faults are reported, not hidden. A test
  pins the kill table shown above.
- CI runs `ruff check`, `ruff format --check` and `pytest` on Python 3.12, 3.13 and 3.14.
- Design choices, and the alternatives that lost, are written down in [DECISIONS.md](DECISIONS.md).

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

To re-record the example traffic, start the demo API on port 8000 and run
`uv run python examples/record_demo.py examples/shop.har`. Then regenerate `examples/suite` with
the commands in `tests/test_end_to_end.py`.

## License

[MIT](LICENSE)
