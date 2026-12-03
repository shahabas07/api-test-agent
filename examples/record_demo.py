"""Record traffic from a running demo API into a HAR file.

The HAR in this folder was produced by this script, so the examples use real
responses rather than hand-written fixtures:

    uv run uvicorn demo_api.app:app --port 8000      # in a second terminal
    uv run python examples/record_demo.py examples/shop.har
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2

# A short shopping session: browse, look up some orders (including ones that do
# not exist), then place one valid order and one invalid order.
SESSION: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/products", None),
    ("GET", "/products?category=mugs", None),
    ("GET", "/products?category=kitchen", None),
    ("GET", "/products/1", None),
    ("GET", "/products/4", None),
    ("GET", "/products/99", None),
    ("GET", "/orders", None),
    ("GET", "/orders/1", None),
    ("GET", "/orders/2", None),
    ("GET", "/orders/5", None),
    ("GET", "/orders/999", None),
    (
        "POST",
        "/orders",
        {
            "customer": "Margaret Hamilton",
            "items": [{"product_id": 2, "quantity": 1}, {"product_id": 5, "quantity": 3}],
        },
    ),
    (
        "POST",
        "/orders",
        {"customer": "Margaret Hamilton", "items": [{"product_id": 2, "quantity": 0}]},
    ),
]


def har_headers(headers: httpx2.Headers) -> list[dict[str, str]]:
    return [{"name": name, "value": value} for name, value in headers.multi_items()]


def har_entry(response: httpx2.Response, started: datetime) -> dict[str, Any]:
    """Describe one request and its response as a HAR 1.2 entry."""
    request = response.request
    elapsed_ms = round(response.elapsed.total_seconds() * 1000, 3)
    har_request: dict[str, Any] = {
        "method": request.method,
        "url": str(request.url),
        "httpVersion": "HTTP/1.1",
        "cookies": [],
        "headers": har_headers(request.headers),
        "queryString": [
            {"name": name, "value": value} for name, value in request.url.params.multi_items()
        ],
        "headersSize": -1,
        "bodySize": len(request.content),
    }
    if request.content:
        har_request["postData"] = {
            "mimeType": request.headers.get("content-type", ""),
            "text": request.content.decode(),
        }
    return {
        "startedDateTime": started.isoformat(),
        "time": elapsed_ms,
        "request": har_request,
        "response": {
            "status": response.status_code,
            "statusText": response.reason_phrase,
            "httpVersion": response.http_version,
            "cookies": [],
            "headers": har_headers(response.headers),
            "content": {
                "size": len(response.content),
                "mimeType": response.headers.get("content-type", ""),
                "text": response.text,
            },
            "redirectURL": "",
            "headersSize": -1,
            "bodySize": len(response.content),
        },
        "cache": {},
        "timings": {"send": 0, "wait": elapsed_ms, "receive": 0},
    }


def record(base_url: str) -> dict[str, Any]:
    """Run the shopping session against ``base_url`` and return it as a HAR document."""
    entries = []
    with httpx2.Client(base_url=base_url, timeout=10.0) as client:
        for method, target, body in SESSION:
            started = datetime.now(UTC)
            response = client.request(method, target, json=body)
            entries.append(har_entry(response, started))
    creator = {"name": "api-test-agent example recorder", "version": "0.1.0"}
    return {"log": {"version": "1.2", "creator": creator, "entries": entries}}


def main() -> None:
    parser = argparse.ArgumentParser(description="Record demo API traffic into a HAR file.")
    parser.add_argument("out", type=Path, help="where to write the HAR file")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="demo API address")
    args = parser.parse_args()

    har = record(args.base_url)
    args.out.write_text(json.dumps(har, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded {len(har['log']['entries'])} requests to {args.out}")


if __name__ == "__main__":
    main()
