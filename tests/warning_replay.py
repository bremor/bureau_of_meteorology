"""Synthetic warning replays using the production collector and mocked HTTP."""

from copy import deepcopy
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

import aiohttp

from custom_components.bureau_of_meteorology.PyBoM import collector as collector_module

# Independent URL expectations for the known Darwin fixture coordinates.
BASE = "https://api.weather.bom.gov.au/v1/locations/qvv117"
WARNING_URL = BASE + "/warnings"
HEADERS = {"User-Agent": "MakeThisAPIOpenSource/1.0.0"}

FLOOD = {
    "id": "TEST_FLOOD_001",
    "type": "flood_watch",
    "title": "Synthetic flood watch",
    "short_title": "Flood Watch",
    "state": "NT",
    "warning_group_type": "major",
    "issue_time": "2026-01-01T00:00:00Z",
    "expiry_time": "2026-01-02T00:00:00Z",
    "phase": "new",
}
STORM = {
    **FLOOD,
    "id": "TEST_STORM_002",
    "type": "thunderstorm",
    "title": "Synthetic thunderstorm warning",
    "short_title": "Thunderstorm Warning",
}


def legacy(*warnings, timestamp="2026-01-01T00:00:00Z"):
    """Build synthetic legacy response envelopes, not captured BOM data."""
    return {
        "metadata": {"response_timestamp": timestamp, "copyright": "Synthetic fixture"},
        "data": list(warnings),
    }


EMPTY = legacy()
SINGLE = legacy(FLOOD)
MULTIPLE = legacy(FLOOD, STORM)
UPDATED = legacy(
    {**FLOOD, "issue_time": "2026-01-01T01:00:00Z", "phase": "renewal"},
    timestamp="2026-01-01T01:00:00Z",
)
COORDINATE = {"warnings": []}


@dataclass(frozen=True)
class Frame:
    """One refresh's warning response and independently expected output."""

    payload: dict | None
    expected: dict | None
    success: bool = True
    status: int = 200
    transport_failure: bool = False
    warning_requests: int = 1


SCENARIOS = {
    "no-warnings": [Frame(EMPTY, EMPTY)],
    "single-warning": [Frame(SINGLE, SINGLE)],
    "multiple-warnings": [Frame(MULTIPLE, MULTIPLE)],
    "updated-warning": [Frame(SINGLE, SINGLE), Frame(UPDATED, UPDATED)],
    "resolved-warning": [Frame(SINGLE, SINGLE), Frame(EMPTY, EMPTY)],
    "unchanged-warning": [Frame(SINGLE, SINGLE), Frame(SINGLE, SINGLE)],
    "api-failure": [Frame(SINGLE, SINGLE), Frame(None, SINGLE, False, 503, False, 3)],
    "cold-api-failure": [Frame(None, None, False, 403, False, 3)],
    "transport-failure": [
        Frame(SINGLE, SINGLE),
        Frame(None, SINGLE, False, transport_failure=True, warning_requests=3),
    ],
    "coordinate-empty": [Frame(COORDINATE, COORDINATE)],
}


class Response:
    """Minimal aiohttp response context manager."""

    def __init__(self, payload=None, status=200, transport_failure=False):
        self.payload = payload
        self.status = status
        self.transport_failure = transport_failure

    async def __aenter__(self):
        if self.transport_failure:
            raise aiohttp.ClientConnectionError("Synthetic offline failure")
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return deepcopy(self.payload)


class ReplaySession:
    """Record and validate every HTTP request; never open a socket."""

    def __init__(self, frame, first):
        self.requests = []
        self.errors = []
        self.pending = []
        if first:
            self.pending.append(
                (BASE, Response({"data": {"timezone": "Australia/Darwin"}}))
            )
        self.pending.extend(
            [
                (
                    BASE + "/observations",
                    Response({"data": {"wind": None, "gust": None}}),
                ),
                (BASE + "/forecasts/hourly", Response({"data": []})),
                (BASE + "/forecasts/daily", Response({"data": []})),
            ]
        )
        self.pending.extend(
            (
                WARNING_URL,
                Response(frame.payload, frame.status, frame.transport_failure),
            )
            for _ in range(frame.warning_requests)
        )
        self.expected_urls = [url for url, _ in self.pending]
        self.headers = []

    def open(self, **kwargs):
        self.headers.append(kwargs)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def get(self, url):
        self.requests.append(url)
        if not self.pending or self.pending[0][0] != url:
            self.errors.append(f"Unexpected URL: {url}")
            raise AssertionError(self.errors[-1])
        return self.pending.pop(0)[1]


async def replay(scenario):
    """Run production async_update for each frame and return recorded evidence."""
    collector = collector_module.Collector(-12.463763, 130.844398)
    results = []
    for index, frame in enumerate(SCENARIOS[scenario]):
        session = ReplaySession(frame, first=index == 0)
        cache_before = deepcopy(collector._cache["warnings"])
        # Mock only the HTTP session factory and retry delay. The collector,
        # cache, formatters and geohash logic are not replaced.
        with (
            patch.object(collector_module.aiohttp, "ClientSession", session.open),
            patch.object(collector_module.asyncio, "sleep", new_callable=AsyncMock),
        ):
            await collector.async_update(no_throttle=True)
        actual = deepcopy(collector.warnings_data)
        checks = {
            "response_matches": actual == frame.expected,
            "refresh_status_matches": collector.last_update_success is frame.success,
            "request_sequence_matches": session.requests == session.expected_urls,
            "all_responses_consumed": not session.pending and not session.errors,
            "session_headers_match": session.headers == [{"headers": HEADERS}],
            "warning_request_count_matches": session.requests.count(WARNING_URL)
            == frame.warning_requests,
            "cache_matches": (
                collector._cache["warnings"]["data"] == frame.expected
                if frame.success
                else collector._cache["warnings"] == cache_before
            ),
        }
        results.append(
            {
                "refresh": index + 1,
                "original": deepcopy(frame.payload),
                "collector": actual,
                "expected": deepcopy(frame.expected),
                "last_update_success": collector.last_update_success,
                "http_status": None if frame.transport_failure else frame.status,
                "transport_failure": frame.transport_failure,
                "requests": session.requests,
                "warning_requests": session.requests.count(WARNING_URL),
                "checks": checks,
                "passed": all(checks.values()),
            }
        )
    return collector, results
