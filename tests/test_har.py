import base64
import json

import pytest
from pydantic import ValidationError

from api_test_agent.har import Exchange, load_exchanges, load_har, parse_har, save_exchanges


def har(*entries: dict) -> dict:
    return {"log": {"version": "1.2", "entries": list(entries)}}


def entry(
    url: str = "http://api.test/orders/1",
    *,
    method: str = "GET",
    status: int = 200,
    mime_type: str = "application/json",
    text: str | None = '{"id": 1}',
    post_data: dict | None = None,
) -> dict:
    request: dict = {"method": method, "url": url, "headers": [{"name": "Cookie", "value": "x"}]}
    if post_data is not None:
        request["postData"] = post_data
    content = {"size": 0, "mimeType": mime_type, "text": text}
    return {"request": request, "response": {"status": status, "content": content}}


def test_a_json_call_becomes_an_exchange():
    result = parse_har(har(entry("http://api.test/orders?status=paid", text='[{"id": 1}]')))

    assert result.exchanges == [
        Exchange(
            method="GET",
            origin="http://api.test",
            path="/orders",
            query="status=paid",
            status=200,
            response_body=[{"id": 1}],
        )
    ]
    assert result.skipped == {}


def test_json_request_bodies_are_kept():
    post_data = {"mimeType": "application/json", "text": '{"customer": "Ada"}'}

    result = parse_har(har(entry(method="post", status=201, post_data=post_data)))

    assert result.exchanges[0].method == "POST"
    assert result.exchanges[0].request_body == {"customer": "Ada"}


@pytest.mark.parametrize(
    "mime_type",
    ["application/json", "application/json; charset=utf-8", "application/problem+json"],
)
def test_json_media_types_are_recognised(mime_type):
    assert len(parse_har(har(entry(mime_type=mime_type))).exchanges) == 1


def test_escaped_characters_outside_the_basic_plane_are_decoded():
    result = parse_har(har(entry(text='{"note": "\\ud83c\\udf81 gift"}')))

    assert result.exchanges[0].response_body == {"note": "\U0001f381 gift"}


def test_base64_encoded_bodies_are_decoded():
    encoded = base64.b64encode(b'{"id": 7}').decode()
    raw = entry()
    raw["response"]["content"] |= {"text": encoded, "encoding": "base64"}

    assert parse_har(har(raw)).exchanges[0].response_body == {"id": 7}


def test_non_api_traffic_is_skipped_and_counted():
    form = {"mimeType": "application/x-www-form-urlencoded", "text": "a=1"}
    result = parse_har(
        har(
            entry("http://api.test/", mime_type="text/html", text="<html></html>"),
            entry("http://api.test/logo.png", mime_type="image/png", text=None),
            entry(text=""),
            entry(text="{not json"),
            entry(text='{"total": NaN}'),
            entry(text='{"total": 1e999}'),
            entry(text='{"name": "\\ud800"}'),
            entry(method="POST", post_data=form),
            entry(),
        )
    )

    assert len(result.exchanges) == 1
    assert result.skipped == {
        "non-JSON response": 2,
        "empty response body": 1,
        "invalid JSON response body": 4,
        "non-JSON request body": 1,
    }


def test_an_origin_keeps_only_calls_to_that_server():
    result = parse_har(
        har(
            entry("http://api.test/orders"),
            entry("http://api.test:8080/orders"),
            entry("http://cdn.test/config.json"),
        ),
        origin="http://api.test/",
    )

    assert [exchange.origin for exchange in result.exchanges] == ["http://api.test"]
    assert result.skipped == {"different origin": 2}


@pytest.mark.parametrize("origin", ["api.test", "http://api.test/v1", "http://api.test?x=1"])
def test_an_origin_must_be_just_scheme_host_and_port(origin):
    with pytest.raises(ValueError, match="an origin looks like"):
        parse_har(har(entry()), origin=origin)


def test_credentials_in_the_url_are_dropped():
    result = parse_har(har(entry("https://ada:s3cret@api.test/orders/1")))

    assert result.exchanges[0].origin == "https://api.test"


def test_malformed_har_is_rejected():
    with pytest.raises(ValidationError):
        parse_har({"log": {"entries": [{"request": {"url": "http://api.test/"}}]}})


def test_exchanges_round_trip_through_a_file(tmp_path):
    exchanges = parse_har(har(entry(), entry("http://api.test/orders"))).exchanges
    path = tmp_path / "out" / "exchanges.json"

    save_exchanges(exchanges, path)

    assert load_exchanges(path) == exchanges
    assert "Cookie" not in path.read_text()


def test_the_recorded_example_imports_cleanly(example_har):
    result = load_har(example_har)

    assert result.skipped == {}
    assert len(result.exchanges) == len(json.loads(example_har.read_text())["log"]["entries"])
    assert {exchange.origin for exchange in result.exchanges} == {"http://127.0.0.1:8000"}
    assert {exchange.status for exchange in result.exchanges} == {200, 201, 404, 422}
