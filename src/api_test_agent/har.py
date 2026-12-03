"""Import HAR files and normalise their entries into simple exchange records.

HAR ("HTTP Archive") is the format exported by browser dev tools, Playwright and
proxies such as Charles, Fiddler or mitmproxy. Only JSON API calls are kept;
everything else (HTML pages, scripts, images, ...) is skipped and counted, so it
is clear what was left out and why.
"""

import base64
import binascii
import json
import math
from collections import Counter
from pathlib import Path
from typing import NoReturn
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter
from pydantic.alias_generators import to_camel


class Exchange(BaseModel):
    """One recorded API call: the request that was sent and the response that came back.

    Headers, cookies and any ``user:password@`` part of the URL are not kept,
    because they usually carry credentials. Query strings and request bodies are
    kept exactly as recorded so they can be replayed, which means a recording
    should be checked for secrets before tests generated from it are committed.
    """

    method: str
    origin: str
    path: str
    query: str = ""
    status: int
    request_body: JsonValue = None
    response_body: JsonValue = None


class ImportResult(BaseModel):
    exchanges: list[Exchange]
    skipped: dict[str, int]
    """How many HAR entries were left out, keyed by reason."""


class _Skip(Exception):
    """Raised for a HAR entry that is not a JSON API call; the message is the reason."""


# The subset of HAR 1.2 that the importer reads. Unknown fields are ignored.
class _HarModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)


class _HarContent(_HarModel):
    mime_type: str = ""
    text: str | None = None
    encoding: str | None = None


class _HarPostData(_HarModel):
    mime_type: str = ""
    text: str | None = None


class _HarRequest(_HarModel):
    method: str
    url: str
    post_data: _HarPostData | None = None


class _HarResponse(_HarModel):
    status: int
    content: _HarContent


class _HarEntry(_HarModel):
    request: _HarRequest
    response: _HarResponse


class _HarLog(_HarModel):
    entries: list[_HarEntry]


class _HarFile(_HarModel):
    log: _HarLog


def load_har(path: Path, origin: str | None = None) -> ImportResult:
    """Read a HAR file and keep its JSON API calls, optionally only those to ``origin``."""
    return parse_har(json.loads(path.read_text(encoding="utf-8-sig")), origin)


def parse_har(data: object, origin: str | None = None) -> ImportResult:
    """Normalise the JSON API calls in an already-parsed HAR document.

    ``origin`` (``scheme://host[:port]``) keeps only calls to that server, which
    is useful for browser recordings that also contain analytics and CDN traffic.
    """
    wanted = _normalise_origin(origin) if origin is not None else None
    har = _HarFile.model_validate(data)
    exchanges: list[Exchange] = []
    skipped: Counter[str] = Counter()
    for entry in har.log.entries:
        try:
            if wanted is not None and _origin(urlsplit(entry.request.url)) != wanted:
                raise _Skip("different origin")
            exchanges.append(_to_exchange(entry))
        except _Skip as skip:
            skipped[str(skip)] += 1
    return ImportResult(exchanges=exchanges, skipped=dict(skipped))


_EXCHANGE_LIST = TypeAdapter(list[Exchange])


def save_exchanges(exchanges: list[Exchange], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_EXCHANGE_LIST.dump_json(exchanges, indent=2) + b"\n")


def load_exchanges(path: Path) -> list[Exchange]:
    return _EXCHANGE_LIST.validate_json(path.read_bytes())


def _to_exchange(entry: _HarEntry) -> Exchange:
    request, response = entry.request, entry.response
    if not _is_json(response.content.mime_type):
        raise _Skip("non-JSON response")
    response_body = _parse_json(_content_text(response.content), "response")

    request_body = None
    if request.post_data is not None and request.post_data.text:
        if not _is_json(request.post_data.mime_type):
            raise _Skip("non-JSON request body")
        request_body = _parse_json(request.post_data.text, "request")

    url = urlsplit(request.url)
    return Exchange(
        method=request.method.upper(),
        origin=_origin(url),
        path=url.path or "/",
        query=url.query,
        status=response.status,
        request_body=request_body,
        response_body=response_body,
    )


def _origin(url: SplitResult) -> str:
    """``scheme://host[:port]``, without any ``user:password@`` part."""
    return f"{url.scheme}://{url.netloc.rpartition('@')[2]}"


def _normalise_origin(origin: str) -> str:
    url = urlsplit(origin)
    if not url.scheme or not url.netloc or url.path.strip("/") or url.query:
        raise ValueError(f"an origin looks like https://api.example.com, not {origin!r}")
    return _origin(url)


def _is_json(mime_type: str) -> bool:
    media_type = mime_type.split(";")[0].strip().lower()
    return media_type.endswith("/json") or media_type.endswith("+json")


def _content_text(content: _HarContent) -> str:
    if not content.text:
        raise _Skip("empty response body")
    if content.encoding != "base64":
        return content.text
    try:
        return base64.b64decode(content.text).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as error:
        raise _Skip("undecodable response body") from error


def _parse_json(text: str, side: str) -> JsonValue:
    try:
        value = json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
        # A lone surrogate such as "\ud800" parses, but cannot be written as UTF-8.
        json.dumps(value, ensure_ascii=False).encode()
    except ValueError as error:  # JSONDecodeError and UnicodeEncodeError are ValueErrors
        raise _Skip(f"invalid JSON {side} body") from error
    return value


# Python's json module accepts NaN, Infinity and overflowing numbers such as
# 1e999, but none of them is valid JSON or can be written back out.
def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{text} is too large for a float")
    return value
