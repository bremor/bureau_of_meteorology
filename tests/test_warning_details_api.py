"""Mocked transport tests for the dormant V2 warning details endpoint."""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import aiohttp
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM import warning_details_api
from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    API_BASE,
    DEFAULT_HEADERS,
    BoMApiError,
    NewApiClient,
)
from custom_components.bureau_of_meteorology.PyBoM.warning_details_api import (
    WarningDetailsApiError,
    fetch_warning_details,
)


class Response:
    """Provide a streamed body and record resource consumption."""

    def __init__(
        self,
        chunks=(),
        *,
        status=200,
        headers=None,
        content_type="application/json",
        content_length=None,
        error=None,
    ):
        self.chunks = chunks
        self.status = status
        self.headers = headers or {}
        self.content_type = content_type
        self.content_length = content_length
        self.error = error
        self.content = self
        self.read_count = 0
        self.exited = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        self.exited = True

    async def iter_chunked(self, size):
        assert size == 64 * 1024
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk
        if self.error is not None:
            raise self.error


class Session:
    """Record the exact request and prevent any network access."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


@pytest.mark.parametrize("product_id", ["IDQ00000", "IDD00001", "IDY99999"])
@pytest.mark.asyncio
async def test_warning_details_returns_raw_json_with_bounded_request(product_id):
    payload = {
        "ref": {"product": {"number": product_id}},
        "meta": {"issue_datetime_utc": "2026-01-01T00:00:00Z"},
        "warning": {"id": product_id, "info": [{"summary": "Synthetic text"}]},
    }
    body = json.dumps(payload).encode()
    response = Response([body[:10], body[10:]], content_length=len(body))
    session = Session(response)

    assert await fetch_warning_details(session, product_id) == payload
    assert session.calls == [
        (
            f"{API_BASE}/warnings/warning/{product_id}",
            {
                "headers": {**DEFAULT_HEADERS, "Accept-Encoding": "identity"},
                "timeout": aiohttp.ClientTimeout(total=15),
                "allow_redirects": False,
                "auto_decompress": False,
                "raise_for_status": False,
            },
        )
    ]
    assert response.exited
    assert response.read_count == 2


@pytest.mark.parametrize(
    "product_id",
    [
        None,
        123,
        "",
        "IDQ1234",
        "IDQ123456",
        "idq12345",
        "IDQ１２３４５",
        "IDQ12345\n",
        " IDQ12345",
        "IDQ12345/other",
        "../IDQ12345",
        "IDQ12345%2fother",
        "IDQ12345?x=1",
        "IDQ12345#fragment",
        "https://example.invalid/IDQ12345",
        "//example.invalid/IDQ12345",
        "IDQ12345\\other",
        "legacy_IDQ12345",
    ],
)
@pytest.mark.asyncio
async def test_invalid_product_id_never_requests(product_id):
    session = Session(Response())
    with pytest.raises(ValueError, match="Invalid warning product ID"):
        await fetch_warning_details(session, product_id)
    assert not session.calls


@pytest.mark.parametrize(
    ("status", "retry_after"),
    [
        (301, None),
        (302, None),
        (307, None),
        (308, None),
        (204, None),
        (400, None),
        (401, None),
        (403, None),
        (404, None),
        (429, "120"),
        (429, "Thu, 10 Dec 2026 00:00:00 GMT"),
        (500, None),
        (503, "600"),
    ],
)
@pytest.mark.asyncio
async def test_http_failure_preserves_status_without_reading_or_retrying(
    status, retry_after
):
    headers = {"Location": "https://example.invalid/elsewhere"}
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    response = Response([b"not read"], status=status, headers=headers)
    session = Session(response)

    with pytest.raises(WarningDetailsApiError) as caught:
        await fetch_warning_details(session, "IDQ00000")

    assert isinstance(caught.value, BoMApiError)
    assert caught.value.status == status
    assert caught.value.url == f"{API_BASE}/warnings/warning/IDQ00000"
    assert caught.value.retry_after == retry_after
    assert len(session.calls) == 1
    assert response.read_count == 0
    assert response.exited


def test_existing_api_error_constructor_is_unchanged():
    error = BoMApiError(503, "https://example.invalid")
    assert error.status == 503
    assert error.url == "https://example.invalid"
    assert not hasattr(error, "retry_after")
    assert str(error) == "BoM API request to https://example.invalid returned HTTP 503"


@pytest.mark.parametrize("content_type", ["text/html", "text/plain", "image/png"])
@pytest.mark.asyncio
async def test_non_json_content_is_rejected_before_reading(content_type):
    response = Response([b"{}"], content_type=content_type)
    with pytest.raises(ValueError, match="not JSON"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.read_count == 0
    assert response.exited


@pytest.mark.asyncio
async def test_structured_json_media_type_is_accepted():
    response = Response([b"{}"], content_type="application/vnd.example+json")
    assert await fetch_warning_details(Session(response), "IDQ00000") == {}


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate"])
@pytest.mark.asyncio
async def test_unexpected_content_encoding_is_rejected(encoding):
    response = Response([b"{}"], headers={"Content-Encoding": encoding})
    with pytest.raises(ValueError, match="content encoding"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.read_count == 0
    assert response.exited


@pytest.mark.asyncio
async def test_declared_oversize_is_rejected_before_reading():
    response = Response(
        [b"{}"], content_length=warning_details_api.WARNING_DETAILS_MAX_BYTES + 1
    )
    with pytest.raises(ValueError, match="size limit"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.read_count == 0
    assert response.exited


@pytest.mark.parametrize("content_length", [None, 2])
@pytest.mark.asyncio
async def test_stream_limit_applies_without_trusting_content_length(
    monkeypatch, content_length
):
    monkeypatch.setattr(warning_details_api, "WARNING_DETAILS_MAX_BYTES", 8)
    response = Response([b"{", b" " * 8, b"}"], content_length=content_length)
    with pytest.raises(ValueError, match="size limit"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.read_count == 2
    assert response.exited


@pytest.mark.asyncio
async def test_exact_limit_is_accepted(monkeypatch):
    monkeypatch.setattr(warning_details_api, "WARNING_DETAILS_MAX_BYTES", 8)
    response = Response([b"{", b" " * 6, b"}"], content_length=8)
    assert await fetch_warning_details(Session(response), "IDQ00000") == {}
    assert response.exited


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"\xff",
        b"{} trailing",
        b"[" * 2000,
        b'{"x": NaN}',
        b'{"x": Infinity}',
        b'{"x": -Infinity}',
    ],
)
@pytest.mark.asyncio
async def test_invalid_json_raises_value_error(body):
    response = Response([body])
    with pytest.raises(ValueError, match="Invalid warning details JSON"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.exited


@pytest.mark.parametrize("body", [b"null", b"[]", b"true", b"123", b'"text"'])
@pytest.mark.asyncio
async def test_non_object_json_raises_type_error(body):
    response = Response([body])
    with pytest.raises(TypeError, match="not a JSON object"):
        await fetch_warning_details(Session(response), "IDQ00000")
    assert response.exited


@pytest.mark.parametrize(
    "error",
    [TimeoutError(), aiohttp.ClientConnectionError(), aiohttp.ClientPayloadError()],
)
@pytest.mark.asyncio
async def test_transport_errors_propagate_without_retries(error):
    response = Response([b"{"], error=error)
    session = Session(response)
    with pytest.raises(type(error)) as caught:
        await fetch_warning_details(session, "IDQ00000")
    assert caught.value is error
    assert len(session.calls) == 1
    assert response.exited


@pytest.mark.asyncio
async def test_cancellation_propagates_and_releases_response():
    response = Response(error=asyncio.CancelledError())
    session = Session(response)
    with pytest.raises(asyncio.CancelledError):
        await fetch_warning_details(session, "IDQ00000")
    assert len(session.calls) == 1
    assert response.exited


@pytest.mark.asyncio
async def test_client_delegates_to_details_transport_with_existing_session():
    response = Response([b'{"warning": {}}'])
    session = Session(response)
    client = NewApiClient(session)

    assert await client.warning_details("IDQ00000") == {"warning": {}}
    assert len(session.calls) == 1
    url, options = session.calls[0]
    assert url == f"{API_BASE}/warnings/warning/IDQ00000"
    assert options["auto_decompress"] is False
    assert response.exited


@pytest.mark.asyncio
async def test_client_delegates_to_image_transport_using_its_session(monkeypatch):
    """The cache's fetch callback must exist on the real API client."""
    fetch = AsyncMock(return_value=b"\x89PNG\r\n\x1a\nexample")
    monkeypatch.setattr(warning_details_api, "fetch_warning_image", fetch)
    session = object()
    client = NewApiClient(session)
    url = f"{API_BASE}/products/IDQ21047"

    assert await client.warning_image(url) == b"\x89PNG\r\n\x1a\nexample"
    fetch.assert_awaited_once_with(session, url)


@pytest.mark.asyncio
async def test_warning_image_transport_uses_bounded_png_endpoint():
    body = b"\x89PNG\r\n\x1a\nexample"
    response = Response([body], content_type="image/png", content_length=len(body))
    session = Session(response)
    url = f"{API_BASE}/products/IDQ21047"

    assert await warning_details_api.fetch_warning_image(session, url) == body
    assert session.calls == [
        (
            url,
            {
                "headers": {**DEFAULT_HEADERS, "Accept-Encoding": "identity"},
                "timeout": aiohttp.ClientTimeout(
                    total=warning_details_api.IMAGE_DOWNLOAD_TIMEOUT_SECONDS
                ),
                "allow_redirects": False,
                "auto_decompress": False,
                "raise_for_status": False,
            },
        )
    ]
    assert response.exited


@pytest.mark.parametrize(
    "url",
    [
        "http://api.bom.gov.au/apikey/v1/products/IDQ21047",
        "https://example.invalid/apikey/v1/products/IDQ21047",
        "https://api.bom.gov.au/apikey/v1/products/IDQ21047?extra=1",
        "https://api.bom.gov.au/apikey/v1/warnings/warning/IDQ21047",
        "https://api.bom.gov.au/apikey/v1/products/IDQ21047/extra",
        "/products/IDQ21047",
    ],
)
@pytest.mark.asyncio
async def test_warning_image_transport_rejects_unsupported_urls(url):
    session = Session(Response(content_type="image/png"))
    with pytest.raises(ValueError, match="Invalid image product URL"):
        await warning_details_api.fetch_warning_image(session, url)
    assert session.calls == []


@pytest.mark.asyncio
async def test_warning_image_transport_rejects_non_png():
    session = Session(Response([b"not a png"], content_type="text/html"))
    with pytest.raises(ValueError, match="Invalid image response"):
        await warning_details_api.fetch_warning_image(
            session, f"{API_BASE}/products/IDQ21047"
        )
    assert session.response.exited
