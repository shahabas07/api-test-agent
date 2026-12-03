"""A small shop API used to record example traffic and to check generated tests.

Run it with ``uvicorn demo_api.app:app``. Switch on faults with the ``FAULTS``
environment variable (see ``demo_api.faults``). Each fault is a plain ``if`` at
the place where the real bug would live, so it is easy to find and read.
"""

import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from demo_api.faults import parse_faults

SLOW_RESPONSE_SECONDS = 1.5
CURRENCY = "EUR"


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    category: str
    price: float
    in_stock: bool = True


@dataclass(frozen=True)
class OrderLine:
    product_id: int
    quantity: int
    unit_price: float


@dataclass(frozen=True)
class Order:
    id: int
    customer: str
    status: str
    lines: tuple[OrderLine, ...]
    created_at: str


SEED_PRODUCTS = (
    Product(1, "Espresso Cup", "mugs", 8.0),
    Product(2, "Travel Mug", "mugs", 18.5),
    Product(3, "Pour-over Kettle", "kitchen", 42.0),
    Product(4, "Coffee Grinder", "kitchen", 64.9, in_stock=False),
    Product(5, "Paper Filters (100)", "supplies", 4.25),
    Product(6, "Descaling Tablets", "supplies", 6.75),
)

SEED_ORDERS = (
    Order(
        1,
        "Ada Lovelace",
        "paid",
        (OrderLine(1, 2, 8.0), OrderLine(5, 1, 4.25)),
        "2026-11-02T09:15:00Z",
    ),
    Order(
        2,
        "Grace Hopper",
        "shipped",
        (OrderLine(3, 1, 42.0), OrderLine(6, 2, 6.75)),
        "2026-11-03T14:40:00Z",
    ),
    Order(3, "Alan Turing", "pending", (OrderLine(2, 1, 18.5),), "2026-11-05T08:05:00Z"),
    Order(
        4,
        "Katherine Johnson",
        "paid",
        (OrderLine(4, 1, 64.9), OrderLine(5, 2, 4.25)),
        "2026-11-06T17:20:00Z",
    ),
    Order(
        5,
        "Edsger Dijkstra",
        "shipped",
        (OrderLine(1, 4, 8.0), OrderLine(2, 2, 18.5), OrderLine(6, 1, 6.75)),
        "2026-11-08T11:00:00Z",
    ),
    Order(
        6,
        "Barbara Liskov",
        "paid",
        (OrderLine(3, 1, 42.0), OrderLine(5, 3, 4.25)),
        "2026-11-09T16:45:00Z",
    ),
)


class OrderLineIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)


class OrderIn(BaseModel):
    customer: str = Field(min_length=1)
    items: list[OrderLineIn] = Field(min_length=1)


def create_app(faults: frozenset[str] = frozenset()) -> FastAPI:
    """Build an app with its own fresh in-memory data and the given faults switched on."""
    app = FastAPI(title="Demo shop API")
    products = {product.id: product for product in SEED_PRODUCTS}
    orders = {order.id: order for order in SEED_ORDERS}

    def product_json(product: Product) -> dict[str, Any]:
        return {
            "id": product.id,
            "name": product.name,
            "category": product.category,
            "price": str(product.price) if "wrong_type" in faults else product.price,
            "currency": CURRENCY,
            "in_stock": product.in_stock,
        }

    def order_json(order: Order) -> dict[str, Any]:
        counted_lines = order.lines[:-1] if "wrong_total" in faults else order.lines
        body = {
            "id": order.id,
            "customer": order.customer,
            "status": order.status.upper() if "bad_enum" in faults else order.status,
            "items": [
                {
                    "product_id": line.product_id,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                }
                for line in order.lines
            ],
            "total": round(sum(line.quantity * line.unit_price for line in counted_lines), 2),
            "currency": CURRENCY,
            "created_at": order.created_at,
        }
        if "missing_field" in faults:
            del body["created_at"]
        return body

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/products")
    def list_products(category: str | None = None) -> list[dict[str, Any]]:
        if "slow_response" in faults:
            time.sleep(SLOW_RESPONSE_SECONDS)
        if "empty_list" in faults:
            return []
        selected = list(products.values())
        if category is not None and "ignored_filter" not in faults:
            selected = [product for product in selected if product.category == category]
        return [product_json(product) for product in selected]

    @app.get("/products/{product_id}")
    def get_product(product_id: int) -> dict[str, Any]:
        if product_id not in products:
            raise HTTPException(status_code=404, detail="Product not found")
        return product_json(products[product_id])

    @app.get("/orders")
    def list_orders() -> list[dict[str, Any]]:
        return [order_json(order) for order in orders.values()]

    @app.get("/orders/{order_id}")
    def get_order(order_id: int) -> dict[str, Any]:
        if order_id not in orders:
            raise HTTPException(status_code=404, detail="Order not found")
        return order_json(orders[order_id])

    @app.post("/orders", status_code=201)
    def create_order(order_in: OrderIn, response: Response) -> dict[str, Any]:
        lines = []
        for item in order_in.items:
            if item.product_id not in products:
                raise HTTPException(status_code=422, detail=f"Unknown product {item.product_id}")
            lines.append(OrderLine(item.product_id, item.quantity, products[item.product_id].price))
        order = Order(
            id=max(orders) + 1,
            customer=order_in.customer,
            status="pending",
            lines=tuple(lines),
            created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        orders[order.id] = order
        if "wrong_status" in faults:
            response.status_code = 200
        return order_json(order)

    return app


app = create_app(parse_faults(os.environ.get("FAULTS", "")))
