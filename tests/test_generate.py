import ast
import json

import pytest

from api_test_agent.generate import (
    GENERATED_MARKER,
    LINE_WIDTH,
    CaseSpec,
    RecordedCases,
    case_name,
    generate_suite,
    py_literal,
    resource_of,
    write_suite,
)
from api_test_agent.har import load_har
from api_test_agent.infer import ApiModel, Endpoint, RequestExample, ResponseShape, infer_model


@pytest.fixture
def example_model(example_har) -> ApiModel:
    return infer_model(load_har(example_har).exchanges)


def function_names(source: str) -> list[str]:
    return [node.name for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)]


def one_endpoint(method: str, path: str, *requests: RequestExample) -> ApiModel:
    shape = ResponseShape(status=200, observations=len(requests), body_schema={}, examples=requests)
    endpoint = Endpoint(method=method, path=path, responses=[shape])
    return ApiModel(origin="http://api.test", endpoints=[endpoint])


def test_the_suite_has_support_files_and_one_module_per_resource(example_model):
    assert sorted(generate_suite(example_model)) == [
        "conftest.py",
        "pytest.ini",
        "schemas.json",
        "test_api_orders.py",
        "test_api_products.py",
    ]


def test_there_is_one_test_per_endpoint_and_status(example_model):
    files = generate_suite(example_model)

    assert function_names(files["test_api_orders.py"]) == [
        "test_get_orders_returns_200",
        "test_post_orders_returns_201",
        "test_post_orders_returns_422",
        "test_get_orders_by_id_returns_200",
        "test_get_orders_by_id_returns_404",
    ]
    assert "GET /orders/{id} 200" in json.loads(files["schemas.json"])


def test_generated_python_is_valid(example_model):
    for name, source in generate_suite(example_model).items():
        if name.endswith(".py"):
            compile(source, name, "exec")


def test_generation_is_deterministic(example_model):
    assert generate_suite(example_model) == generate_suite(example_model)


@pytest.mark.parametrize(
    ("method", "path", "status", "expected"),
    [
        ("GET", "/orders/{id}", 200, "test_get_orders_by_id_returns_200"),
        (
            "DELETE",
            "/orders/{id}/items/{id2}",
            204,
            "test_delete_orders_by_id_items_by_id2_returns_204",
        ),
        ("GET", "/", 200, "test_get_root_returns_200"),
        ("GET", "/v1/gift-cards", 200, "test_get_v1_gift_cards_returns_200"),
    ],
)
def test_case_names_describe_endpoint_and_status(method, path, status, expected):
    assert case_name(method, path, status) == expected


def test_modules_are_named_after_the_first_fixed_path_segment():
    assert resource_of("/orders/{id}") == "orders"
    assert resource_of("/gift-cards") == "gift_cards"
    assert resource_of("/") == "root"


def test_a_single_request_is_written_inline():
    model = one_endpoint("GET", "/orders", RequestExample(path="/orders", query="status=paid"))

    source = generate_suite(model)["test_api_orders.py"]

    assert 'response = client.get("/orders?status=paid")' in source
    assert "import pytest" not in source


def test_requests_that_differ_become_parameters():
    model = one_endpoint(
        "PUT",
        "/orders/{id}",
        RequestExample(path="/orders/1", body={"note": "gift"}),
        RequestExample(path="/orders/2", body={"note": "rush"}),
    )

    source = generate_suite(model)["test_api_orders.py"]

    assert '("target", "body")' in source
    assert '("/orders/1", {"note": "gift"})' in source
    assert "def test_put_orders_by_id_returns_200(client, assert_schema, target, body):" in source
    assert "response = client.put(target, json=body)" in source


def test_methods_without_a_json_shortcut_use_client_request():
    model = one_endpoint(
        "DELETE", "/orders/{id}", RequestExample(path="/orders/1", body={"reason": "duplicate"})
    )

    source = generate_suite(model)["test_api_orders.py"]

    assert 'response = client.request("DELETE", "/orders/1", json=body)' in source


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        3,
        2.5,
        'café "quoted"',
        "\U0001f381 gift\nwrap",
        [],
        {},
        ("x",),
        {"items": [{"id": 1}, None]},
    ],
)
def test_literals_round_trip(value):
    assert ast.literal_eval(py_literal(value)) == value


def test_non_ascii_text_stays_readable():
    assert py_literal("café") == '"café"'


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_numbers_without_a_literal_are_rejected(value):
    with pytest.raises(ValueError, match="no literal form"):
        py_literal({"total": value})


def test_long_literals_wrap_one_item_per_line():
    value = {"items": [{"product_id": n, "quantity": n + 1} for n in range(8)]}

    wrapped = py_literal(value, indent=4)

    lines = wrapped.splitlines()
    assert (lines[0], lines[1], lines[-1]) == ("{", '        "items": [', "    }")
    assert all(len(line) <= LINE_WIDTH for line in lines)
    assert ast.literal_eval(wrapped) == value


def test_the_latency_budget_is_configurable(example_model):
    source = generate_suite(example_model, max_latency_ms=250)["test_api_orders.py"]

    assert "MAX_LATENCY_MS = 250" in source


class ExtraCases:
    """Stands in for another case source, such as a future LLM proposing edge cases."""

    def __init__(self, schema_key: str | None) -> None:
        self.schema_key = schema_key

    def cases(self, model: ApiModel) -> list[CaseSpec]:
        return [
            CaseSpec(
                name="test_get_orders_with_an_unknown_status_filter",
                description="Filtering by a status nobody uses still returns a list.",
                method="GET",
                endpoint="/orders",
                status=200,
                schema_key=self.schema_key,
                requests=[RequestExample(path="/orders", query="status=lost")],
            )
        ]


def test_other_case_sources_use_the_same_templates(example_model):
    files = generate_suite(example_model, sources=[ExtraCases("GET /orders 200")])

    assert function_names(files["test_api_orders.py"]) == [
        "test_get_orders_with_an_unknown_status_filter"
    ]
    assert "test_api_products.py" not in files
    assert 'assert_schema(response.json(), "GET /orders 200")' in files["test_api_orders.py"]


def test_sources_are_combined(example_model):
    files = generate_suite(example_model, sources=[RecordedCases(), ExtraCases(None)])

    assert function_names(files["test_api_orders.py"])[-2:] == [
        "test_get_orders_by_id_returns_404",
        "test_get_orders_with_an_unknown_status_filter",
    ]


def test_a_case_without_a_schema_checks_only_status_and_latency(example_model):
    source = generate_suite(example_model, sources=[ExtraCases(None)])["test_api_orders.py"]

    assert "def test_get_orders_with_an_unknown_status_filter(client):" in source
    assert "assert_schema" not in source
    assert "assert response.status_code == 200" in source


def test_cases_must_refer_to_known_schemas(example_model):
    with pytest.raises(ValueError, match="unknown schemas: GET /nowhere 200"):
        generate_suite(example_model, sources=[ExtraCases("GET /nowhere 200")])


def test_colliding_names_get_a_suffix_instead_of_hiding_a_test():
    shape = ResponseShape(
        status=200, observations=1, body_schema={}, examples=[RequestExample(path="/x")]
    )
    endpoints = [
        Endpoint(method="GET", path=path, responses=[shape])
        for path in ("/gift-cards", "/gift_cards")
    ]

    files = generate_suite(ApiModel(origin="http://api.test", endpoints=endpoints))

    assert function_names(files["test_api_gift_cards.py"]) == [
        "test_get_gift_cards_returns_200",
        "test_get_gift_cards_returns_200_2",
    ]


def test_writing_replaces_stale_generated_modules_but_keeps_hand_written_ones(
    tmp_path, example_model
):
    (tmp_path / "test_retired.py").write_text(f'"""Tests for /retired, {GENERATED_MARKER}."""\n')
    (tmp_path / "test_mine.py").write_text("def test_mine():\n    pass\n")

    write_suite(generate_suite(example_model), tmp_path)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "conftest.py",
        "pytest.ini",
        "schemas.json",
        "test_api_orders.py",
        "test_api_products.py",
        "test_mine.py",
    ]


def test_a_suite_can_be_regenerated_in_place(tmp_path, example_model):
    files = generate_suite(example_model)
    write_suite(files, tmp_path)

    write_suite(files, tmp_path)

    assert {path.name: path.read_text() for path in tmp_path.iterdir()} == files


@pytest.mark.parametrize("name", ["conftest.py", "schemas.json", "test_api_orders.py"])
def test_files_that_were_not_generated_are_never_overwritten(tmp_path, example_model, name):
    (tmp_path / name).write_text("mine\n")

    with pytest.raises(FileExistsError, match=f"did not generate: {name}"):
        write_suite(generate_suite(example_model), tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == [name]
