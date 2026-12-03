"""Infer an API model from recorded exchanges: endpoints, status codes and response schemas.

Each schema describes what all recorded responses for one endpoint and status
code had in common (types, required fields), tightened by a few "likely
invariants" that are rarely wrong in practice:

* lists that were never empty must stay non-empty,
* numbers that were never negative must stay non-negative,
* strings that were never blank must stay non-blank,
* a field that repeatedly took one of a few word-like values (such as an
  order status) must keep taking one of them.

Constraints that overfit a small sample are deliberately not inferred: exact
values, the observed min/max of a number, or "integer" just because every
recorded number happened to be whole.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, JsonValue

from api_test_agent.har import Exchange

MAX_EXAMPLES = 5
"""Distinct recorded requests kept per endpoint and status code, for the tests to replay."""

# A string field is enum-like when it was observed at least ENUM_MIN_OBSERVATIONS
# times, took between 2 and ENUM_MAX_VALUES distinct values, each value was seen
# at least twice on average, and every value looks like a word or code ("paid",
# "in_stock", "EUR"). A single repeated value is a constant, not an enum, and
# names, emails, dates and tokens never match the word pattern.
ENUM_MIN_OBSERVATIONS = 4
ENUM_MAX_VALUES = 5
_ENUM_VALUE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")

_ID_SEGMENT = re.compile(r"\d+|[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_METHOD_ORDER = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 3, "DELETE": 4}


class RequestExample(BaseModel):
    """A concrete recorded request that generated tests replay."""

    path: str
    query: str = ""
    body: JsonValue = None

    @property
    def target(self) -> str:
        """The path plus query string, as sent on the wire."""
        return f"{self.path}?{self.query}" if self.query else self.path


class ResponseShape(BaseModel):
    """What the recorded responses with one status code looked like for one endpoint."""

    status: int
    observations: int
    body_schema: dict[str, Any]
    examples: list[RequestExample]


class Endpoint(BaseModel):
    method: str
    path: str
    """A path template such as ``/orders/{id}``."""
    responses: list[ResponseShape]


class ApiModel(BaseModel):
    origin: str
    endpoints: list[Endpoint]


def infer_model(exchanges: Iterable[Exchange]) -> ApiModel:
    """Group exchanges by endpoint and status code and infer a response schema for each group."""
    exchanges = list(exchanges)
    if not exchanges:
        raise ValueError("there are no exchanges to infer from")
    origins = sorted({exchange.origin for exchange in exchanges})
    if len(origins) > 1:
        raise ValueError(
            f"the exchanges come from {len(origins)} origins ({', '.join(origins)}); "
            "import again with --origin to pick one"
        )

    groups: dict[tuple[str, str], dict[int, list[Exchange]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for exchange in exchanges:
        groups[exchange.method, template_path(exchange.path)][exchange.status].append(exchange)

    endpoints = [
        Endpoint(
            method=method,
            path=path,
            responses=[
                _response_shape(status, group) for status, group in sorted(by_status.items())
            ],
        )
        for (method, path), by_status in groups.items()
    ]
    endpoints.sort(
        key=lambda e: (e.path, _METHOD_ORDER.get(e.method, len(_METHOD_ORDER)), e.method)
    )
    return ApiModel(origin=origins[0], endpoints=endpoints)


def template_path(path: str) -> str:
    """Replace ID-like path segments with placeholders.

    ``/orders/42/items/7`` becomes ``/orders/{id}/items/{id2}``. Numeric segments
    and UUIDs count as IDs. Slugs such as ``/products/blue-mug``
    are kept as they are, because they cannot be told apart from fixed path words.
    """
    parts: list[str] = []
    placeholders = 0
    for segment in path.split("/"):
        if _ID_SEGMENT.fullmatch(segment):
            placeholders += 1
            parts.append("{id}" if placeholders == 1 else f"{{id{placeholders}}}")
        else:
            parts.append(segment)
    return "/".join(parts)


def infer_schema(samples: Sequence[JsonValue]) -> dict[str, Any]:
    """Infer a JSON Schema (draft 2020-12) that every sample satisfies."""
    by_type: dict[str, list[Any]] = defaultdict(list)
    for sample in samples:
        by_type[_json_type(sample)].append(sample)
    schemas = [_schema_for_type(json_type, values) for json_type, values in by_type.items()]
    if not schemas:
        return {}
    return schemas[0] if len(schemas) == 1 else {"anyOf": schemas}


def save_model(model: ApiModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_model(path: Path) -> ApiModel:
    return ApiModel.model_validate_json(path.read_bytes())


def _response_shape(status: int, exchanges: list[Exchange]) -> ResponseShape:
    # The same call recorded twice is one piece of evidence, not two.
    unique = {exchange.model_dump_json(): exchange for exchange in exchanges}.values()
    examples: dict[str, RequestExample] = {}
    for exchange in unique:
        example = RequestExample(
            path=exchange.path, query=exchange.query, body=exchange.request_body
        )
        examples.setdefault(example.model_dump_json(), example)
    return ResponseShape(
        status=status,
        observations=len(exchanges),
        body_schema=infer_schema([exchange.response_body for exchange in unique]),
        examples=list(examples.values())[:MAX_EXAMPLES],
    )


def _json_type(value: JsonValue) -> str:
    # bool is checked before numbers because bool is a subclass of int in Python.
    # Whole numbers are not typed "integer": JSON has one number type, and
    # serialisers disagree on whether to write 8 or 8.0.
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _schema_for_type(json_type: str, values: list[Any]) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": json_type}
    if json_type == "object":
        keys = list(dict.fromkeys(key for value in values for key in value))
        if keys:
            schema["properties"] = {
                key: infer_schema([value[key] for value in values if key in value]) for key in keys
            }
        required = [key for key in keys if all(key in value for value in values)]
        if required:
            schema["required"] = required
    elif json_type == "array":
        items = [item for value in values for item in value]
        if items:
            schema["items"] = infer_schema(items)
        if all(values):
            schema["minItems"] = 1
    elif json_type == "string":
        if _looks_like_enum(values):
            schema["enum"] = sorted(set(values))
        elif all(values):
            schema["minLength"] = 1
    elif json_type == "number" and all(value >= 0 for value in values):
        schema["minimum"] = 0
    return schema


def _looks_like_enum(values: list[str]) -> bool:
    distinct = set(values)
    return (
        len(values) >= ENUM_MIN_OBSERVATIONS
        and 2 <= len(distinct) <= ENUM_MAX_VALUES
        and len(values) >= 2 * len(distinct)
        and all(_ENUM_VALUE.fullmatch(value) for value in distinct)
    )
