"""Offline transport tests for the bulletin retrieval helper."""

import asyncio
import json
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest

# Import the HA-independent PyBoM module without running integration setup.
PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_bulletin import (
    BulletinStatus,
    WarningBulletinFetcher,
)

WARNING_ID = "TEST_RC001_IDQ00000"
OTHER_ID = "TEST_RC002_IDQ00001"
URL = "https://api.weather.bom.gov.au/v1/warnings/" + WARNING_ID
PAYLOAD = {
    "metadata": {"issue_time": "2026-01-01T00:00:00Z"},
    "data": {
        "id": WARNING_ID,
        "message": "<p>Synthetic bulletin content.</p>",
        "title": "Synthetic warning",
        "issue_time": "2026-01-01T00:00:00Z",
    },
}


def make_session(payload=PAYLOAD, status=200, headers=None, error=None):
    """Mock the aiohttp transport; no real HTTP session or socket is opened."""
    response = Mock(status=status, headers=headers or {})
    response.json = AsyncMock(return_value=deepcopy(payload), side_effect=error)
    context = AsyncMock()
    context.__aenter__.return_value = response
    context.__aexit__.return_value = False
    session = Mock(spec=aiohttp.ClientSession)
    session.get.return_value = context
    return session, response, context


@pytest.mark.asyncio
async def test_valid_bulletin():
    """Return the complete unparsed envelope and reuse the supplied session."""
    session, response, context = make_session()
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)

    assert result.status is BulletinStatus.SUCCESS
    assert result.payload == PAYLOAD
    assert result.http_status == 200
    session.get.assert_called_once_with(
        URL, timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False
    )
    response.json.assert_awaited_once()
    context.__aexit__.assert_awaited_once()
    session.close.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "warning_id",
    [
        None,
        123,
        "",
        " ",
        "../test",
        "a/b",
        "a?b",
        "a#b",
        "a%2Fb",
        "a\n",
        "é",
        "x" * 129,
    ],
)
async def test_invalid_id(warning_id):
    """Reject invalid and unsafe identifiers before accessing transport."""
    session, _, _ = make_session()
    result = await WarningBulletinFetcher(session).async_fetch(warning_id)
    assert result.status is BulletinStatus.INVALID_ID
    assert result.payload is None
    session.get.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("warning_id", ["IDQ21033", WARNING_ID, "TEST-ID_01"])
async def test_supported_id_shapes(warning_id):
    """Accept plain and composite IDs without guessing a different ID."""
    payload = deepcopy(PAYLOAD)
    payload["data"]["id"] = warning_id
    session, _, _ = make_session(payload)
    result = await WarningBulletinFetcher(session).async_fetch(warning_id)
    assert result.status is BulletinStatus.SUCCESS
    assert session.get.call_args.args == (
        "https://api.weather.bom.gov.au/v1/warnings/" + warning_id,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "not an envelope",
        {},
        {"data": PAYLOAD["data"]},
        {"metadata": [], "data": PAYLOAD["data"]},
        {"metadata": {}, "data": []},
        {"metadata": {}, "data": {"message": "test"}},
        {"metadata": {}, "data": {"id": OTHER_ID, "message": "test"}},
        {"metadata": {}, "data": {"id": WARNING_ID}},
        {"metadata": {}, "data": {"id": WARNING_ID, "message": None}},
        {"metadata": {}, "data": {"id": WARNING_ID, "message": []}},
        {"metadata": {}, "data": {"id": WARNING_ID, "message": " \n"}},
    ],
)
async def test_invalid_response(payload):
    """Reject wrong identities, missing fields and malformed envelopes."""
    session, _, _ = make_session(payload)
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert result.status is BulletinStatus.INVALID_RESPONSE
    assert result.payload is None
    assert session.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        aiohttp.ContentTypeError(Mock(), (), message="Unexpected HTML"),
        json.JSONDecodeError("Invalid JSON", "<html>", 0),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid byte"),
    ],
)
async def test_invalid_response_body(error):
    """Do not accept HTML, invalid JSON or invalid text encoding."""
    session, _, _ = make_session(error=error)
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert result.status is BulletinStatus.INVALID_RESPONSE
    assert result.http_status == 200
    assert session.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (302, BulletinStatus.HTTP_ERROR),
        (404, BulletinStatus.NOT_FOUND),
        (500, BulletinStatus.HTTP_ERROR),
        (503, BulletinStatus.HTTP_ERROR),
    ],
)
async def test_http_failure(status, expected):
    """Return non-success status without parsing or retrying the body."""
    session, response, _ = make_session(status=status)
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert result.status is expected
    assert result.http_status == status
    assert result.payload is None
    response.json.assert_not_awaited()
    assert session.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "retry_after", "expected"),
    [
        (403, None, BulletinStatus.ACCESS_DENIED),
        (429, "120", BulletinStatus.RATE_LIMITED),
        (429, "Wed, 02 Dec 2026 04:00:00 GMT", BulletinStatus.RATE_LIMITED),
        (429, None, BulletinStatus.RATE_LIMITED),
    ],
)
async def test_access_restriction_stops_cycle(status, retry_after, expected):
    """Stop additional bulletin requests after access denial or rate limiting."""
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    session, response, _ = make_session(status=status, headers=headers)
    fetcher = WarningBulletinFetcher(session)
    first = await fetcher.async_fetch(WARNING_ID)
    second = await fetcher.async_fetch(OTHER_ID)
    assert first.status is expected
    assert first.http_status == status
    assert first.retry_after == retry_after
    assert second == first
    assert session.get.call_count == 1
    response.json.assert_not_awaited()


@pytest.mark.asyncio
async def test_service_unavailable_preserves_retry_after():
    """Expose a server retry instruction without scheduling a retry."""
    session, _, _ = make_session(status=503, headers={"Retry-After": "60"})
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert result.retry_after == "60"
    assert session.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError(), BulletinStatus.TIMEOUT),
        (aiohttp.ClientConnectionError("offline"), BulletinStatus.TRANSPORT_ERROR),
        (aiohttp.ClientPayloadError("truncated"), BulletinStatus.TRANSPORT_ERROR),
    ],
)
@pytest.mark.parametrize("during_body", [False, True])
async def test_transport_failure(error, expected, during_body):
    """Handle network and timeout failures both before and during reading."""
    session, response, context = make_session()
    if during_body:
        response.json.side_effect = error
    else:
        context.__aenter__.side_effect = error
    result = await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert result.status is expected
    assert result.payload is None
    assert session.get.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("during_body", [False, True])
async def test_cancellation_propagates(during_body):
    """Never swallow task cancellation during a refresh."""
    session, response, context = make_session()
    if during_body:
        response.json.side_effect = asyncio.CancelledError
    else:
        context.__aenter__.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await WarningBulletinFetcher(session).async_fetch(WARNING_ID)
    assert session.get.call_count == 1


@pytest.mark.asyncio
async def test_independent_bulletins_after_not_found():
    """A missing bulletin must not prevent retrieving another warning."""
    session, response, _ = make_session(status=404)
    fetcher = WarningBulletinFetcher(session)
    assert (await fetcher.async_fetch(WARNING_ID)).status is BulletinStatus.NOT_FOUND
    response.status = 200
    response.json.return_value = {
        "metadata": {},
        "data": {"id": OTHER_ID, "message": "Another synthetic bulletin"},
    }
    assert (await fetcher.async_fetch(OTHER_ID)).status is BulletinStatus.SUCCESS
    assert session.get.call_count == 2
