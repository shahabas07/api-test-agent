"""Faults that can be switched on in the demo API to check whether tests catch them.

Each fault imitates a realistic regression. Enable faults with a comma-separated
``FAULTS`` environment variable, for example ``FAULTS=missing_field,wrong_total``.
"""

FAULTS: dict[str, str] = {
    "wrong_status": "POST /orders answers 200 instead of 201",
    "missing_field": "orders come back without created_at",
    "wrong_type": "product prices come back as strings",
    "bad_enum": "order status values are upper-cased",
    "empty_list": "GET /products returns an empty list with 200",
    "slow_response": "GET /products takes 1.5 seconds",
    "wrong_total": "order totals leave out the last line item",
    "ignored_filter": "GET /products ignores the category filter",
}


def parse_faults(raw: str) -> frozenset[str]:
    """Parse a ``FAULTS`` value such as ``"missing_field, wrong_total"``.

    Unknown names raise instead of being ignored: a typo that silently enabled
    nothing would make a fault look "undetected" when it was never injected.
    """
    names = frozenset(name.strip() for name in raw.split(",") if name.strip())
    unknown = sorted(names - FAULTS.keys())
    if unknown:
        raise ValueError(
            f"unknown fault(s): {', '.join(unknown)}; known faults: {', '.join(FAULTS)}"
        )
    return names
