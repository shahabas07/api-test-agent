"""The demo API behaves like a small shop, and every fault visibly changes that behaviour."""

import time
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from demo_api.app import create_app
from demo_api.faults import FAULTS, parse_faults

NEW_ORDER = {
    "customer": "Margaret Hamilton",
    "items": [{"product_id": 2, "quantity": 1}, {"product_id": 5, "quantity": 3}],
}


def shop(*faults: str) -> TestClient:
    return TestClient(create_app(frozenset(faults)))


def test_products_can_be_filtered_by_category():
    response = shop().get("/products", params={"category": "mugs"})

    assert response.status_code == 200
    assert [product["name"] for product in response.json()] == ["Espresso Cup", "Travel Mug"]


def test_order_total_is_the_sum_of_its_line_items():
    order = shop().get("/orders/5").json()

    line_sum = sum(item["quantity"] * item["unit_price"] for item in order["items"])
    assert order["total"] == line_sum == 75.75


def test_new_orders_are_priced_from_the_catalogue():
    response = shop().post("/orders", json=NEW_ORDER)

    assert response.status_code == 201
    order = response.json()
    assert (order["id"], order["status"], order["total"]) == (7, "pending", 31.25)


@pytest.mark.parametrize(
    "items",
    [[{"product_id": 1, "quantity": 0}], [{"product_id": 99, "quantity": 1}], []],
    ids=["zero-quantity", "unknown-product", "no-items"],
)
def test_invalid_orders_are_rejected(items):
    response = shop().post("/orders", json={"customer": "Margaret Hamilton", "items": items})

    assert response.status_code == 422


@pytest.mark.parametrize("path", ["/products/99", "/orders/999"])
def test_unknown_ids_return_404(path):
    assert shop().get(path).status_code == 404


def test_fault_names_are_read_from_a_comma_separated_list():
    assert parse_faults(" missing_field, wrong_total ,") == {"missing_field", "wrong_total"}
    assert parse_faults("") == frozenset()


def test_unknown_fault_names_are_rejected():
    with pytest.raises(ValueError, match="unknown fault"):
        parse_faults("missing_field,no_such_fault")


def _is_slow(api: TestClient) -> bool:
    started = time.monotonic()
    api.get("/products")
    return time.monotonic() - started >= 1.0


# Each probe returns True when its fault is visible. A fault that changed nothing
# would make the suite look blind to a bug that was never there.
FAULT_PROBES: dict[str, Callable[[TestClient], bool]] = {
    "wrong_status": lambda api: api.post("/orders", json=NEW_ORDER).status_code == 200,
    "missing_field": lambda api: "created_at" not in api.get("/orders/1").json(),
    "wrong_type": lambda api: isinstance(api.get("/products/1").json()["price"], str),
    "bad_enum": lambda api: api.get("/orders/1").json()["status"] == "PAID",
    "empty_list": lambda api: api.get("/products").json() == [],
    "slow_response": _is_slow,
    "wrong_total": lambda api: api.get("/orders/1").json()["total"] != 20.25,
    "ignored_filter": lambda api: len(api.get("/products?category=mugs").json()) == 6,
}


def test_every_fault_has_a_probe():
    assert FAULT_PROBES.keys() == FAULTS.keys()


@pytest.mark.parametrize("fault", list(FAULTS))
def test_fault_is_visible_only_when_switched_on(fault):
    probe = FAULT_PROBES[fault]

    assert not probe(shop())
    assert probe(shop(fault))
