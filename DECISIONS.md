# Design decisions

Each entry names the choice, the main alternative, and why the alternative lost. Several of
these are "not yet" rather than "never"; where that is the case, it says so.

## 1. Start from HAR files, not a live recording proxy

**Alternative:** a recording proxy (for example built on mitmproxy) that captures traffic live.

**Why it lost, for now:** HAR is exported by browser dev tools, Playwright and proxies such as
Charles, Fiddler and mitmproxy, so users can start with a file they already have. Working from files makes every stage
deterministic and testable offline. A proxy needs certificate setup and a heavy dependency, and
it would produce the same `Exchange` model anyway, so it can be added later as another importer.

## 2. Template-based generation, not LLM generation, on day 1

**Alternative:** ask an LLM to write the test code.

**Why it lost:** templates give the same files for the same input every time (a golden test
checks this), cost nothing, work offline and need no API key in CI. LLM output varies between
runs and needs careful review. An LLM is planned as an *optional* source of extra edge cases
behind the `CaseSource` protocol. It will return test-case data (`CaseSpec`), not code, so its
suggestions go through the same templates and the same kill-rate check as everything else.

## 3. Check responses with JSON Schema, not one assertion per field

**Alternative:** generate an `assert` for every field, such as
`assert isinstance(body["total"], float)`.

**Why it lost:** nested responses would turn into long, noisy tests. One schema check reports
every violation with its JSON path (`$[0].price: '8.0' is not of type 'number'`), and JSON
Schema is a standard that could be exported to OpenAPI later. The cost is that a test does not
show its rules inline; `schemas.json` is pretty-printed and keyed by endpoint and status
(`GET /orders/{id} 200`) to make up for it.

## 4. Infer conservative "likely invariants", not exact values or observed ranges

**Alternatives:** snapshot testing (compare the whole recorded body), or the observed min/max of
each number.

**Why they lost:** snapshots catch everything but break on any data change, so teams stop
trusting them. Observed ranges overfit a small recording: a new product that costs more than any
recorded one is not a bug. The rules kept are the ones that are rarely wrong: lists that were
never empty stay non-empty, numbers that were never negative stay non-negative, strings that were
never blank stay non-blank, and a string becomes an enum only with strong evidence: at least 4
observations, 2 to 5 distinct values, each seen twice on average, and every value a short word
or code such as `paid` or `EUR`. One repeated value is a constant, not an enum, and names,
emails and dates never qualify. The same call recorded twice counts as one piece of evidence.

For the same reason, numbers are typed `number`, never `integer`: JSON has one number type, and
a price recorded as `8` may correctly come back as `8.5`.

The price is that semantic bugs, such as a wrong total, survive. `mutate` measures that gap
instead of hiding it, and it is the target of the planned silent-failure detector.

## 5. Allow extra fields in responses

**Alternative:** strict schemas with `additionalProperties: false`.

**Why it lost:** adding a field is a backwards-compatible change for API consumers. Failing on
it would make the suite noisy, and noisy suites get ignored.

## 6. Detect path parameters with a heuristic, not by requiring an OpenAPI spec

**Alternative:** require an OpenAPI document to know the routes.

**Why it lost:** the heuristic works with no documentation at all, and numeric IDs plus UUIDs
cover most REST APIs. The known gap is slugs (`/products/blue-mug`), which look like fixed path
words. Accepting an OpenAPI file to name routes is a sensible later addition, not a requirement.

## 7. Generated suites are standalone

**Alternative:** generated tests import helper functions from `api_test_agent`.

**Why it lost:** a standalone suite needs only pytest, httpx2 and jsonschema, so it can be
committed to any repository and run in CI without this tool installed. Every generated file is
marked on its first line. Regenerating removes only marked modules and refuses to overwrite a
file that is not marked, so hand-written tests in the same folder are safe. Generated modules
are named `test_api_<resource>.py` so they are unlikely to clash with existing test files.

## 8. The suite never guesses its target

**Alternative:** default to the base URL the traffic was recorded against.

**Why it lost:** replayed POSTs create data. A recording made against production must never be
replayed there by accident, so `API_BASE_URL` (or `run --base-url`) is required.

## 9. Run suites in a separate pytest process

**Alternative:** call `pytest.main()` in the same process.

**Why it lost:** Python caches imported test modules, so running suites repeatedly in one
process (as `mutate` does) risks stale results, and a crash in a suite would take the tool down
with it. A subprocess runs the suite exactly as a user or CI job would. Results are read from
JUnit XML, a stable format, rather than by parsing console output.

## 10. Inject faults in the demo API's logic, not with response-rewriting middleware

**Alternative:** a generic middleware that deletes or changes fields in any JSON response.

**Why it lost:** middleware can only fake structural faults. Real regressions live in logic: a
total computed from the wrong lines, or a filter that is ignored. Those are exactly the faults
that show whether tests check meaning or only shape. Each fault is a plain `if` at the place the
bug would live, so it is easy to read. Unknown fault names fail at startup, and a probe test
checks that every fault really changes behaviour, so "survived" never means "was not injected".

## 11. A kill rate needs a green baseline

**Alternative:** count any test failure under a fault as a kill.

**Why it lost:** if the suite already fails against the clean API (because it is stale or
flaky), every fault would look killed and the rate would be meaningless. `mutate` refuses to
report a rate unless the suite passes without faults first.

## 12. Mutation testing at the HTTP boundary, not on source code

**Alternative:** source-code mutation tools such as mutmut, which change the application's code
(for example `<` to `<=`) and rerun its tests.

**Why it lost:** those tools need the application's source and a language-specific setup, and
random syntactic mutants say little about how APIs really break. Named, realistic faults at the
HTTP boundary measure what an API regression suite is for, and the approach works for any app
that can be started with a fault switch.

## 13. A fixed latency budget, not one inferred from recorded timings

**Alternative:** derive a budget per endpoint from the timings in the HAR file.

**Why it lost:** recordings come from different machines and networks, so their timings are
noisy. A generous, explicit budget (1000 ms by default, `generate --max-latency-ms` to change
it) catches real slowdowns without flaky failures.

## 14. Drop headers, cookies and URL passwords on import

**Alternative:** keep them and replay them in the generated tests.

**Why it lost:** they often carry session tokens and API keys, and generated tests get
committed. Copying them would leak secrets. The cost is that authenticated APIs cannot be
replayed yet; supplying auth from the environment at run time is the planned fix.

Query strings and request bodies are kept, because without them there is nothing to replay. They
can carry secrets too (an API key in a URL, a password in a login request), so the README asks
users to check a recording before committing a suite generated from it. Automatic secret
scanning would be a sensible addition.

## 15. Every stage writes a file

**Alternative:** one command that goes straight from a HAR file to tests.

**Why it lost, for now:** `exchanges.json` and `model.json` can be inspected, diffed and
hand-edited before generating, for example to remove an enum that is too strict. Each stage can
also be tested on its own. A convenience command that chains the stages is easy to add later.

## 16. pydantic for the data models

**Alternative:** plain dictionaries or dataclasses.

**Why it lost:** HAR files are untrusted and often messy. pydantic validates them with clear
errors and gives JSON round-trips for `exchanges.json` and `model.json` with no extra code.

## 17. httpx2 rather than httpx

**Alternative:** httpx.

**Why it lost:** the Starlette release under FastAPI deprecates httpx for its test client in
favour of httpx2, the maintained continuation of httpx under the pydantic organisation, with the
same API. Using one HTTP client everywhere keeps the generated suites on the maintained line.

## 18. Ship the demo API in the same package

**Alternative:** a separate package for `demo_api`.

**Why it lost:** tests, examples and `mutate` all need to import it from any directory, and a
second package would add release work for no benefit at this size. It stays a separate
top-level folder, and the only tool code that uses it is the CLI's `mutate` command, which takes
its list of faults from `demo_api.faults`. FastAPI and uvicorn are an optional `demo` extra, so
installing the tool does not pull in a web framework; `mutate` says how to install the extra
when it is missing.
