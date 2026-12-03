import pytest

from api_test_agent.har import Exchange, load_har
from api_test_agent.infer import (
    MAX_EXAMPLES,
    infer_model,
    infer_schema,
    load_model,
    save_model,
    template_path,
)

ORIGIN = "http://api.test"


def call(path: str, status: int = 200, body: object = None, **fields: object) -> Exchange:
    return Exchange(
        method="GET", origin=ORIGIN, path=path, status=status, response_body=body, **fields
    )


@pytest.mark.parametrize(
    ("path", "template"),
    [
        ("/orders/42", "/orders/{id}"),
        ("/orders/42/items/7", "/orders/{id}/items/{id2}"),
        ("/users/3f2b8c1e-9d4a-4b5e-8f6a-1c2d3e4f5a6b", "/users/{id}"),
        ("/orders/latest", "/orders/latest"),
        ("/v1/orders", "/v1/orders"),
        ("/", "/"),
    ],
)
def test_id_like_segments_become_placeholders(path, template):
    assert template_path(path) == template


def test_scalar_types():
    assert infer_schema([True, False]) == {"type": "boolean"}
    assert infer_schema([None]) == {"type": "null"}
    assert infer_schema([3, -1]) == {"type": "number"}


def test_whole_numbers_are_not_assumed_to_be_integers():
    # A price recorded as 8 may legitimately come back as 8.5 next time.
    assert infer_schema([8, 18]) == {"type": "number", "minimum": 0}
    assert infer_schema([1, 2.5]) == {"type": "number", "minimum": 0}


def test_mixed_types_become_any_of():
    assert infer_schema(["gift", None]) == {
        "anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]
    }


def test_fields_present_in_every_sample_are_required():
    schema = infer_schema([{"id": 1, "note": "gift"}, {"id": 2}])

    assert schema["required"] == ["id"]
    assert list(schema["properties"]) == ["id", "note"]


def test_lists_that_were_never_empty_must_stay_non_empty():
    assert infer_schema([[1], [2, 3]]) == {
        "type": "array",
        "items": {"type": "number", "minimum": 0},
        "minItems": 1,
    }
    assert "minItems" not in infer_schema([[1], []])


def test_blank_strings_were_seen_so_none_are_required():
    assert infer_schema(["", "gift"]) == {"type": "string"}


def test_repeating_single_word_strings_become_an_enum():
    assert infer_schema(["paid", "shipped", "paid", "shipped"]) == {
        "type": "string",
        "enum": ["paid", "shipped"],
    }


@pytest.mark.parametrize(
    "values",
    [
        ["paid", "shipped", "paid"],
        ["a", "b", "c", "a", "b", "c", "d"],
        ["EUR", "EUR", "EUR", "EUR"],
        ["Ada Lovelace", "Ada Lovelace", "Alan Turing", "Alan Turing"],
        ["ada@example.com", "ada@example.com", "alan@example.com", "alan@example.com"],
        ["2026-11-02", "2026-11-02", "2026-11-03", "2026-11-03"],
        ["a" * 33, "a" * 33, "b" * 33, "b" * 33],
    ],
    ids=[
        "too-few-observations",
        "values-barely-repeat",
        "a-constant",
        "names",
        "emails",
        "dates",
        "tokens",
    ],
)
def test_enums_need_strong_evidence(values):
    assert "enum" not in infer_schema(values)


def test_exchanges_are_grouped_by_endpoint_and_status():
    model = infer_model(
        [
            call("/orders/1", body={"id": 1}),
            call("/orders/2", body={"id": 2}),
            call("/orders/999", status=404, body={"detail": "Order not found"}),
            call("/orders", body=[], query="status=paid"),
        ]
    )

    assert model.origin == ORIGIN
    summary = [(e.method, e.path, [r.status for r in e.responses]) for e in model.endpoints]
    assert summary == [("GET", "/orders", [200]), ("GET", "/orders/{id}", [200, 404])]
    by_id_ok = model.endpoints[1].responses[0]
    assert by_id_ok.observations == 2
    assert [example.target for example in by_id_ok.examples] == ["/orders/1", "/orders/2"]
    assert model.endpoints[0].responses[0].examples[0].target == "/orders?status=paid"


def test_repeated_identical_calls_are_counted_but_are_not_extra_evidence():
    paid = call("/orders/1", body={"status": "paid"})
    shipped = call("/orders/2", body={"status": "shipped"})

    shape = infer_model([paid] * 4 + [shipped] * 4).endpoints[0].responses[0]

    assert shape.observations == 8
    assert [example.target for example in shape.examples] == ["/orders/1", "/orders/2"]
    # Two distinct bodies are too little evidence for an enum, however often they repeat.
    assert "enum" not in shape.body_schema["properties"]["status"]


def test_replayed_examples_are_capped():
    model = infer_model([call(f"/orders/{n}", body={"id": n}) for n in range(1, 10)])

    assert len(model.endpoints[0].responses[0].examples) == MAX_EXAMPLES


def test_traffic_from_several_origins_is_rejected():
    other = call("/orders", body=[]).model_copy(update={"origin": "http://cdn.test"})

    with pytest.raises(ValueError, match="2 origins"):
        infer_model([call("/orders", body=[]), other])


def test_the_example_traffic_yields_the_expected_model(example_har):
    model = infer_model(load_har(example_har).exchanges)

    summary = [(e.method, e.path, [r.status for r in e.responses]) for e in model.endpoints]
    assert summary == [
        ("GET", "/orders", [200]),
        ("POST", "/orders", [201, 422]),
        ("GET", "/orders/{id}", [200, 404]),
        ("GET", "/products", [200]),
        ("GET", "/products/{id}", [200, 404]),
    ]
    order = model.endpoints[0].responses[0].body_schema["items"]
    assert order["properties"]["status"]["enum"] == ["paid", "pending", "shipped"]
    assert order["properties"]["items"]["minItems"] == 1
    assert order["properties"]["total"] == {"type": "number", "minimum": 0}
    # Every order was in EUR, but one repeated value is a constant, not an enum.
    assert order["properties"]["currency"] == {"type": "string", "minLength": 1}
    assert "created_at" in order["required"]


def test_a_model_round_trips_through_a_file(tmp_path, example_har):
    model = infer_model(load_har(example_har).exchanges)
    path = tmp_path / "model.json"

    save_model(model, path)

    assert load_model(path) == model
