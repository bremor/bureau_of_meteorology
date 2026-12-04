"""Synthetic offline regression tests for core warning enrichment."""

import asyncio
import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest

# Reuse the POC's HA-independent import convention for the PyBoM helpers.
sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
    ),
)
from PyBoM import warning_bulletin as module
from PyBoM.warning_parser import parse_warning_bulletin

WARNING = {
    "id": "TEST_FLOOD_001",
    "issue_time": "2026-01-01T00:00:00Z",
    "type": "flood_watch",
}
OTHER = {**WARNING, "id": "TEST_STORM_002"}
TEXT = "<p>Summary: Synthetic flood.</p><p>Weather Situation: A trough.</p>"
FIELDS = {"summary": "Synthetic flood.", "weather_situation": "A trough."}


def legacy(*warnings):
    return {"metadata": {"copyright": "Synthetic fixture"}, "data": list(warnings)}


def bulletin(warning=WARNING, message=TEXT):
    return {"metadata": {}, "data": {**warning, "message": message}}


class Response:
    def __init__(self, payload=None, status=200, headers=None, error=None, raw=None):
        self.status = status
        self.headers = headers or {}
        self.error = error
        self.content_type = "application/json"
        self.content = self
        self.raw = json.dumps(payload).encode() if raw is None else raw

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *_args):
        return False

    async def iter_chunked(self, size):
        for offset in range(0, len(self.raw), size):
            yield self.raw[offset : offset + size]


def session(*responses):
    client = Mock(spec=aiohttp.ClientSession)
    client.get.side_effect = list(responses)
    return client


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1000)
    monkeypatch.setattr(
        module,
        "time",
        SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1780000000),
    )
    return clock


@pytest.mark.parametrize(
    "message",
    [
        TEXT,
        "<h3>Warning Summary</h3><p>Synthetic flood.</p><h3>Weather Situation:</h3><p>A trough.</p>",
        "<p><b>Summary:</b> Synthetic flood.</p><p><strong>Weather Situation:</strong> A trough.</p>",
        "<div>Summary:<br>Synthetic flood.<br>Weather Situation:<br>A trough.</div>",
        "SUMMARY: Synthetic flood.\nWEATHER SITUATION: A trough.",
        "<p>Summary: Synthetic flood.<p>Weather Situation: A trough.",
    ],
)
def test_label_formats(message):
    assert parse_warning_bulletin(bulletin(message=message)) == FIELDS


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            '<h2>Flood Warning</h2><p class="date">Issued at 10 am</p><p>Flood Warning Number: 2</p><p>Water is rising.</p><h3>Safety Advice</h3><p>Stay safe.</p>',
            {"summary": "Water is rising."},
        ),
        (
            "<h2>Flood Warning</h2><p>Intro.</p><h3>Summary</h3><p>Explicit.</p>",
            {"summary": "Explicit."},
        ),
        ("<h2>Flood Warning</h2><p>Flood Safety Advice: Stay safe.</p>", {}),
        ("<p>Summary:</p><h3>Next Issue</h3><p>Tomorrow.</p>", {}),
        ("<p>Weather Situation:</p><p>Details: Unrelated.</p>", {}),
        (
            "<script>Summary: Fake.</script><table><tr><td>Summary: Fake.</td></tr></table><p>Summary: A &amp; B&nbsp;are <em>likely</em>.</p>",
            {"summary": "A & B are likely."},
        ),
        ("<p>Summary: &lt;img src='example'&gt;</p>", {}),
        ("<p>Summary: data:image/png;base64,AAAA</p>", {}),
        (
            "<p>Summary: A storm.<img src='data:image/png;base64,AAAA'></p>",
            {"summary": "A storm."},
        ),
        ("<p>Summary: " + "x" * 9000 + "</p>", {}),
        (
            "<p>Weather Situation: Wind &lt; 50 km/h.</p>",
            {"weather_situation": "Wind < 50 km/h."},
        ),
        ("<p>Unlabelled text.</p>", {}),
    ],
)
def test_optional_fields_and_flood_layout(message, expected):
    assert parse_warning_bulletin(bulletin(message=message)) == expected


@pytest.mark.asyncio
async def test_revision_lifecycle_and_isolation(clock):
    cache = module.WarningBulletins()
    revised = {**WARNING, "issue_time": "2026-01-01T01:00:00Z"}
    client = session(
        Response(bulletin()),
        Response(bulletin(OTHER)),
        Response(bulletin(revised)),
        Response(bulletin()),
    )
    original = legacy(
        {**WARNING, "summary": "Existing text", "extra": {"list": [1]}}, OTHER
    )
    snapshot = deepcopy(original)
    result = await cache.enrich(client, original)
    assert result == legacy({**FIELDS, **original["data"][0]}, {**OTHER, **FIELDS})
    assert original == snapshot
    result["data"][0]["extra"]["list"].append(2)
    result["data"][1]["summary"] = "Changed"
    assert (await cache.enrich(client, original))["data"][1]["summary"] == FIELDS[
        "summary"
    ]
    assert original == snapshot
    assert client.get.call_count == 2
    assert await cache.enrich(client, legacy(revised)) == legacy({**revised, **FIELDS})
    assert set(cache._fields) == {(revised["id"], revised["issue_time"])}
    assert await cache.enrich(client, legacy()) == legacy()
    assert not cache._fields and not cache._retry_at
    assert await cache.enrich(client, legacy(WARNING)) == legacy({**WARNING, **FIELDS})
    assert client.get.call_count == 4
    client.get.assert_called_with(
        module.URL_WARNING_BULLETIN + WARNING["id"],
        timeout=module.REQUEST_TIMEOUT,
        allow_redirects=False,
    )
    client.close.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        Response(status=404),
        Response(status=500),
        Response(status=302),
        Response(error=aiohttp.ClientConnectionError()),
        Response(error=TimeoutError()),
        Response(raw=b"invalid json"),
        Response(bulletin(OTHER)),
        Response(bulletin({**WARNING, "issue_time": "other"})),
        Response({"data": bulletin()["data"]}),
    ],
)
async def test_failure_isolated_and_recovers(response, clock):
    cache = module.WarningBulletins()
    client = session(response, Response(bulletin(OTHER)), Response(bulletin()))
    base = legacy(WARNING, OTHER)
    expected = legacy(WARNING, {**OTHER, **FIELDS})
    assert await cache.enrich(client, base) == expected
    clock.now += module.FAILURE_COOLDOWN - 1
    assert await cache.enrich(client, base) == expected
    assert client.get.call_count == 2
    clock.now += 1
    assert await cache.enrich(client, base) == legacy(
        {**WARNING, **FIELDS}, {**OTHER, **FIELDS}
    )
    assert client.get.call_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 429, 503])
async def test_endpoint_restrictions_survive_empty_list(status, clock):
    cache = module.WarningBulletins()
    client = session(
        Response(status=status, headers={"Retry-After": "1800"}),
        Response(bulletin(OTHER)),
    )
    base = legacy(WARNING, OTHER)
    assert await cache.enrich(client, base) == base
    await cache.enrich(client, legacy())
    clock.now += 1799
    assert await cache.enrich(client, base) == base
    assert client.get.call_count == 1
    clock.now += 1
    if status in (401, 403):
        assert await cache.enrich(client, legacy(OTHER)) == legacy(OTHER)
        assert client.get.call_count == 1
    else:
        assert await cache.enrich(client, legacy(OTHER)) == legacy({**OTHER, **FIELDS})
        assert client.get.call_count == 2


@pytest.mark.asyncio
async def test_invalid_expired_stale_and_missing_fields(clock):
    cache = module.WarningBulletins()
    client = session(Response(bulletin(message="<p>Unlabelled text.</p>")))
    base = legacy(
        {**WARNING, "id": "../bad"},
        {"id": "TEST"},
        {**OTHER, "expiry_time": "2000-01-01T00:00:00Z"},
        None,
        WARNING,
    )
    assert await cache.enrich(client, base, allow_requests=False) == base
    client.get.assert_not_called()
    assert await cache.enrich(client, base) == base
    assert await cache.enrich(client, base) == base
    assert client.get.call_count == 1
    assert cache._fields == {(WARNING["id"], WARNING["issue_time"]): {}}


@pytest.mark.asyncio
async def test_limits_and_cancellation(clock, monkeypatch):
    cache = module.WarningBulletins()
    monkeypatch.setattr(module, "MAX_RESPONSE_BYTES", 100)
    monkeypatch.setattr(module, "MAX_REVISIONS", 2)
    monkeypatch.setattr(module, "MAX_REQUESTS", 1)
    client = session(Response(raw=b"x" * 101), Response(error=asyncio.CancelledError()))
    base = legacy(WARNING, OTHER, {**OTHER, "id": "TEST_THIRD"})
    assert await cache.enrich(client, base) == base
    assert len(cache._retry_at) == 1
    with pytest.raises(asyncio.CancelledError):
        await cache.enrich(client, base)
    assert client.get.call_count == 2


def test_retry_after_http_date_and_invalid(clock):
    from email.utils import formatdate

    assert (
        module._retry_delay(formatdate(module.time.time() + 3600, usegmt=True)) == 3600
    )
    assert module._retry_delay("invalid") == module.FAILURE_COOLDOWN
    assert module._retry_delay("1") == module.FAILURE_COOLDOWN


@pytest.mark.asyncio
async def test_cached_only_refresh_and_request_budget(clock, monkeypatch):
    cache = module.WarningBulletins()
    monkeypatch.setattr(module, "MAX_REVISIONS", 2)
    monkeypatch.setattr(module, "MAX_REQUESTS", 1)
    third = {**WARNING, "id": "TEST_THIRD"}
    base = legacy(WARNING, OTHER, third)
    client = session(Response(bulletin()), Response(bulletin(OTHER)))
    first = legacy({**WARNING, **FIELDS}, OTHER, third)
    assert await cache.enrich(client, base) == first
    assert await cache.enrich(client, base, allow_requests=False) == first
    assert client.get.call_count == 1
    expected = legacy({**WARNING, **FIELDS}, {**OTHER, **FIELDS}, third)
    assert await cache.enrich(client, base) == expected
    assert await cache.enrich(client, base) == expected
    assert len(cache._fields) == 2
    assert client.get.call_count == 2


@pytest.mark.asyncio
async def test_unexpected_parser_failure_does_not_stop_other_warnings(
    clock, monkeypatch
):
    original = module.parse_warning_bulletin

    def parse(payload):
        if payload["data"]["id"] == WARNING["id"]:
            raise RuntimeError("Synthetic parser failure")
        return original(payload)

    monkeypatch.setattr(module, "parse_warning_bulletin", parse)
    client = session(Response(bulletin()), Response(bulletin(OTHER)))
    assert await module.WarningBulletins().enrich(
        client, legacy(WARNING, OTHER)
    ) == legacy(WARNING, {**OTHER, **FIELDS})
