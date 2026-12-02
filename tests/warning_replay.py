"""Synthetic warning replays using the production collector and mocked HTTP."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import aiohttp

from custom_components.bureau_of_meteorology.PyBoM import collector as collector_module
from custom_components.bureau_of_meteorology.PyBoM.warning_cache import (
    WarningBulletinCache,
)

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
    bulletins: tuple = ()
    elapsed: float = 0  # Seconds advanced before this refresh.


BASELINE_SCENARIOS = {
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


BULLETIN_URL = "https://api.weather.bom.gov.au/v1/warnings/"
FLOOD_SUMMARY = "Synthetic flood summary."
STORM_SUMMARY = "Synthetic thunderstorm summary."
SITUATION = "Synthetic unstable air mass."


def bulletin(warning, message):
    """Build a synthetic individual bulletin with the same revision."""
    return {"metadata": {}, "data": {**warning, "message": message}}


def enriched(warning, status="complete", **fields):
    """Build expected output independently of the enrichment implementation."""
    return {**warning, **fields, "enrichment_status": status}


def detail(warning, message, status=200, headers=None):
    """Describe one expected bulletin request and its synthetic response."""
    return (warning["id"], bulletin(warning, message), status, headers or {})


FLOOD_DETAIL = detail(FLOOD, f"<p>Summary: {FLOOD_SUMMARY}</p>")
STORM_DETAIL = detail(
    STORM,
    f"<p>Summary: {STORM_SUMMARY}</p><p>Weather situation: {SITUATION}</p>",
)
FLOOD_ENRICHED = enriched(FLOOD, summary=FLOOD_SUMMARY)
STORM_ENRICHED = enriched(STORM, summary=STORM_SUMMARY, weather_situation=SITUATION)
REVISED = UPDATED["data"][0]
REVISED_SUMMARY = "Synthetic revised summary."
REVISED_DETAIL = detail(REVISED, f"Summary: {REVISED_SUMMARY}")
REVISED_EXPECTED = legacy(
    enriched(REVISED, summary=REVISED_SUMMARY),
    timestamp=UPDATED["metadata"]["response_timestamp"],
)
ENRICHED_SINGLE = legacy(FLOOD_ENRICHED)
ENRICHED_MULTIPLE = legacy(FLOOD_ENRICHED, STORM_ENRICHED)
FIRST = Frame(SINGLE, ENRICHED_SINGLE, bulletins=(FLOOD_DETAIL,))

ENRICHMENT_SCENARIOS = {
    "enrichment-empty": [Frame(EMPTY, EMPTY)],
    "enrichment-single": [FIRST],
    "enrichment-multiple": [
        Frame(MULTIPLE, ENRICHED_MULTIPLE, bulletins=(FLOOD_DETAIL, STORM_DETAIL))
    ],
    "enrichment-updated": [
        FIRST,
        Frame(UPDATED, REVISED_EXPECTED, bulletins=(REVISED_DETAIL,)),
    ],
    "enrichment-unchanged": [FIRST, Frame(SINGLE, ENRICHED_SINGLE)],
    "enrichment-resolved": [FIRST, Frame(EMPTY, EMPTY)],
    "enrichment-stale-bulletin": [
        FIRST,
        Frame(
            UPDATED,
            legacy(
                enriched(REVISED, "unavailable"),
                timestamp=UPDATED["metadata"]["response_timestamp"],
            ),
            bulletins=(FLOOD_DETAIL,),
        ),
    ],
    "enrichment-partial-failure": [
        Frame(
            MULTIPLE,
            legacy(enriched(FLOOD, "unavailable"), STORM_ENRICHED),
            bulletins=(detail(FLOOD, "", 404), STORM_DETAIL),
        )
    ],
    "enrichment-invalid-bulletin": [
        Frame(
            MULTIPLE,
            legacy(enriched(FLOOD, "unavailable"), STORM_ENRICHED),
            bulletins=((FLOOD["id"], {"data": []}, 200, {}), STORM_DETAIL),
        )
    ],
    "enrichment-http-failure": [
        Frame(
            MULTIPLE,
            legacy(enriched(FLOOD, "unavailable"), STORM_ENRICHED),
            bulletins=(detail(FLOOD, "", 503), STORM_DETAIL),
        )
    ],
    "enrichment-access-denied": [
        Frame(
            MULTIPLE,
            legacy(enriched(FLOOD, "unavailable"), enriched(STORM, "unavailable")),
            bulletins=(detail(FLOOD, "", 403),),
        )
    ],
    "enrichment-rate-limited": [
        Frame(
            MULTIPLE,
            legacy(enriched(FLOOD, "unavailable"), enriched(STORM, "unavailable")),
            bulletins=(detail(FLOOD, "", 429, {"Retry-After": "120"}),),
        )
    ],
    "enrichment-no-fields": [
        Frame(
            SINGLE,
            legacy(enriched(FLOOD, "unavailable")),
            bulletins=(detail(FLOOD, "<h2>Unrecognised content</h2>"),),
        )
    ],
    "enrichment-list-http-failure": [
        FIRST,
        Frame(None, ENRICHED_SINGLE, False, 503, warning_requests=3),
    ],
    "enrichment-list-transport-failure": [
        FIRST,
        Frame(None, SINGLE, False, transport_failure=True, warning_requests=3),
    ],
    "enrichment-coordinate-unsupported": [Frame(COORDINATE, COORDINATE)],
}
UNAVAILABLE = legacy(enriched(FLOOD, "unavailable"))
BOTH_UNAVAILABLE = legacy(
    enriched(FLOOD, "unavailable"), enriched(STORM, "unavailable")
)
EXPIRED = legacy({**FLOOD, "expiry_time": "2026-01-01T00:10:00Z"})
EXPIRED_ENRICHED = legacy(enriched(EXPIRED["data"][0], summary=FLOOD_SUMMARY))
CACHE_SCENARIOS = {
    "cache-resolved-reappears": [FIRST, Frame(EMPTY, EMPTY), FIRST],
    "cache-expired": [
        Frame(EXPIRED, EXPIRED_ENRICHED, bulletins=(FLOOD_DETAIL,)),
        Frame(
            EXPIRED, legacy(enriched(EXPIRED["data"][0], "not_applicable")), elapsed=600
        ),
    ],
    "cache-duplicate-revision": [
        Frame(
            legacy(FLOOD, FLOOD),
            legacy(FLOOD_ENRICHED, FLOOD_ENRICHED),
            bulletins=(FLOOD_DETAIL,),
        ),
    ],
    "cache-revision-invalidation": [
        FIRST,
        Frame(UPDATED, REVISED_EXPECTED, bulletins=(REVISED_DETAIL,)),
        FIRST,
    ],
    "cache-temporary-failure": [
        Frame(SINGLE, UNAVAILABLE, bulletins=(detail(FLOOD, "", 503),)),
        Frame(SINGLE, UNAVAILABLE, elapsed=899),
        Frame(SINGLE, ENRICHED_SINGLE, bulletins=(FLOOD_DETAIL,), elapsed=1),
    ],
    "cache-new-revision-after-failure": [
        Frame(SINGLE, UNAVAILABLE, bulletins=(detail(FLOOD, "", 503),)),
        Frame(UPDATED, REVISED_EXPECTED, bulletins=(REVISED_DETAIL,)),
    ],
    "cache-access-denied-persistent": [
        Frame(MULTIPLE, BOTH_UNAVAILABLE, bulletins=(detail(FLOOD, "", 403),)),
        Frame(EMPTY, EMPTY),
        Frame(MULTIPLE, BOTH_UNAVAILABLE, elapsed=3600),
    ],
    "cache-rate-limit-retry-after": [
        Frame(
            MULTIPLE,
            BOTH_UNAVAILABLE,
            bulletins=(detail(FLOOD, "", 429, {"Retry-After": "1800"}),),
        ),
        Frame(EMPTY, EMPTY, elapsed=900),
        Frame(MULTIPLE, BOTH_UNAVAILABLE, elapsed=899),
        Frame(
            MULTIPLE,
            ENRICHED_MULTIPLE,
            bulletins=(FLOOD_DETAIL, STORM_DETAIL),
            elapsed=1,
        ),
    ],
    "cache-rate-limit-http-date": [
        Frame(
            MULTIPLE,
            BOTH_UNAVAILABLE,
            bulletins=(
                detail(
                    FLOOD, "", 429, {"Retry-After": "Thu, 01 Jan 2026 00:30:00 GMT"}
                ),
            ),
        ),
        Frame(MULTIPLE, BOTH_UNAVAILABLE, elapsed=1799),
        Frame(
            MULTIPLE,
            ENRICHED_MULTIPLE,
            bulletins=(FLOOD_DETAIL, STORM_DETAIL),
            elapsed=1,
        ),
    ],
    "cache-service-unavailable-retry-after": [
        Frame(
            MULTIPLE,
            BOTH_UNAVAILABLE,
            bulletins=(detail(FLOOD, "", 503, {"Retry-After": "1800"}),),
        ),
        Frame(MULTIPLE, BOTH_UNAVAILABLE, elapsed=1799),
        Frame(
            MULTIPLE,
            ENRICHED_MULTIPLE,
            bulletins=(FLOOD_DETAIL, STORM_DETAIL),
            elapsed=1,
        ),
    ],
    "cache-hit-while-blocked": [
        FIRST,
        Frame(
            MULTIPLE,
            legacy(FLOOD_ENRICHED, enriched(STORM, "unavailable")),
            bulletins=(detail(STORM, "", 403),),
        ),
        Frame(MULTIPLE, legacy(FLOOD_ENRICHED, enriched(STORM, "unavailable"))),
    ],
    "cache-recover-after-list-failure": [
        FIRST,
        Frame(None, SINGLE, False, transport_failure=True, warning_requests=3),
        Frame(SINGLE, ENRICHED_SINGLE),
    ],
}
# Stage 5: independent expectations for rich fields and their cached revision.
DETAIL_WARNING = {**FLOOD, "id": "TEST_IDQ00000"}
DETAIL_SINGLE = legacy(DETAIL_WARNING)
DETAIL_URL = "https://www.bom.gov.au/warning/flood-warning/IDQ00000"
DETAIL_REF = {"title": "Full bulletin", "url": DETAIL_URL}
DETAIL_MESSAGE = (
    "<h2>Flood Warning</h2><p>Flood Warning Number: 5</p>"
    "<p>Flooding continues.</p><p>Water levels are rising.</p>"
    "<h3>Example River:</h3><p>Further rises are possible.</p>"
    "<h3>Flood Safety Advice:</h3><ul><li>Stay out of flood water.</li></ul>"
    "<h3>Next Issue:</h3><p>Tomorrow morning.</p>"
    "<h3>Validity Period:</h3><p>Until tomorrow evening.</p>"
    f'<h3>Reference Links</h3><a href="{DETAIL_URL}">Full bulletin</a>'
)
DETAIL_EXPECTED = legacy(
    enriched(
        DETAIL_WARNING,
        summary="Flooding continues.",
        warning_number=5,
        details="Water levels are rising.\nExample River:\nFurther rises are possible.",
        safety_advice="Stay out of flood water.",
        next_issue="Tomorrow morning.",
        validity_period="Until tomorrow evening.",
        warning_url=DETAIL_URL,
        reference_links=[DETAIL_REF],
    )
)
DETAIL_REVISED = {**DETAIL_WARNING, "issue_time": "2026-01-01T01:00:00Z"}
DETAIL_REVISED_LIST = legacy(DETAIL_REVISED)
DETAIL_REVISED_EXPECTED = legacy(
    enriched(DETAIL_REVISED, summary="Revised flood summary.")
)
ENRICHMENT_SCENARIOS["enrichment-extended-details"] = [
    Frame(
        DETAIL_SINGLE,
        DETAIL_EXPECTED,
        bulletins=(detail(DETAIL_WARNING, DETAIL_MESSAGE),),
    ),
    Frame(DETAIL_SINGLE, DETAIL_EXPECTED),
    Frame(
        DETAIL_REVISED_LIST,
        DETAIL_REVISED_EXPECTED,
        bulletins=(detail(DETAIL_REVISED, "Summary: Revised flood summary."),),
    ),
    Frame(DETAIL_REVISED_LIST, DETAIL_REVISED_EXPECTED),
    Frame(EMPTY, EMPTY),
]
ENRICHMENT_SCENARIOS["enrichment-extended-single"] = ENRICHMENT_SCENARIOS[
    "enrichment-extended-details"
][:1]
# Stage 6: river gauge observations, revision changes and cache reuse.
RIVER_TABLE = (
    "<h3>Latest River Heights:</h3><table><thead><tr><th>Location</th>"
    "<th>Height of River (m)</th><th>Tendency</th>"
    "<th>Date/Time of Observation</th></tr></thead><tbody>"
    "<tr><td>Example River at Town</td><td>4.25</td><td>Rising</td>"
    "<td>9:00 AM WED</td></tr>"
    "<tr><td>Example Creek at Bridge</td><td>1.5</td><td>Steady</td>"
    "<td>8:55 AM WED</td></tr></tbody></table>"
)
# The current live schema identifies units in each cell, not in the header.
RIVER_CURRENT_TABLE = (
    RIVER_TABLE.replace("Height of River (m)", "River Height")
    .replace("Date/Time of Observation", "Time of Observation")
    .replace("<td>4.25</td>", "<td>4.25 m</td>")
    .replace("<td>1.5</td>", "<td>1.5&nbsp;m</td>")
    .replace("9:00 AM WED", "9:00&nbsp;AM&nbsp;WED")
)
RIVER_MESSAGE = DETAIL_MESSAGE + RIVER_CURRENT_TABLE
RIVER_OBSERVATIONS = [
    {
        "location": "Example River at Town",
        "height": 4.25,
        "unit": "m",
        "tendency": "rising",
        "observation_time": "9:00 AM WED",
    },
    {
        "location": "Example Creek at Bridge",
        "height": 1.5,
        "unit": "m",
        "tendency": "steady",
        "observation_time": "8:55 AM WED",
    },
]
RIVER_EXPECTED = legacy(
    {**DETAIL_EXPECTED["data"][0], "river_heights": RIVER_OBSERVATIONS}
)
RIVER_REVISED_MESSAGE = "<p>Summary: Revised flood summary.</p>" + RIVER_TABLE.replace(
    "4.25", "4.50"
).replace("9:00 AM WED", "10:00 AM WED")
RIVER_REVISED_EXPECTED = legacy(
    enriched(
        DETAIL_REVISED,
        summary="Revised flood summary.",
        river_heights=[
            {
                **RIVER_OBSERVATIONS[0],
                "height": 4.5,
                "observation_time": "10:00 AM WED",
            },
            RIVER_OBSERVATIONS[1],
        ],
    )
)
RIVER_NO_TABLE = {**DETAIL_REVISED, "issue_time": "2026-01-01T02:00:00Z"}
RIVER_NO_TABLE_LIST = legacy(RIVER_NO_TABLE)
RIVER_NO_TABLE_EXPECTED = legacy(
    enriched(RIVER_NO_TABLE, summary="No observations available.")
)
ENRICHMENT_SCENARIOS["enrichment-river-heights"] = [
    Frame(
        DETAIL_SINGLE,
        RIVER_EXPECTED,
        bulletins=(detail(DETAIL_WARNING, RIVER_MESSAGE),),
    ),
    Frame(DETAIL_SINGLE, RIVER_EXPECTED),
    Frame(
        DETAIL_REVISED_LIST,
        RIVER_REVISED_EXPECTED,
        bulletins=(detail(DETAIL_REVISED, RIVER_REVISED_MESSAGE),),
    ),
    Frame(DETAIL_REVISED_LIST, RIVER_REVISED_EXPECTED),
    Frame(
        RIVER_NO_TABLE_LIST,
        RIVER_NO_TABLE_EXPECTED,
        bulletins=(detail(RIVER_NO_TABLE, "Summary: No observations available."),),
    ),
    Frame(EMPTY, EMPTY),
]
ENRICHMENT_SCENARIOS["enrichment-river-heights-single"] = ENRICHMENT_SCENARIOS[
    "enrichment-river-heights"
][:1]
SCENARIOS = {**BASELINE_SCENARIOS, **ENRICHMENT_SCENARIOS, **CACHE_SCENARIOS}


class ReplayClock:
    """Deterministic time for expiry and cooldown tests; no real waiting."""

    def __init__(self):
        self.elapsed = 0.0
        self.start = datetime(2026, 1, 1, tzinfo=UTC).timestamp()

    def monotonic(self):
        return self.elapsed

    def wall_time(self):
        return self.start + self.elapsed

    def cache(self):
        return WarningBulletinCache(monotonic=self.monotonic, wall_time=self.wall_time)


class Response:
    """Minimal aiohttp response context manager."""

    def __init__(self, payload=None, status=200, transport_failure=False, headers=None):
        self.payload = payload
        self.status = status
        self.transport_failure = transport_failure
        self.headers = headers or {}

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
        self.pending.extend(
            (BULLETIN_URL + warning_id, Response(payload, status, headers=headers))
            for warning_id, payload, status, headers in frame.bulletins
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

    def get(self, url, **kwargs):
        self.requests.append(url)
        expected_kwargs = (
            {"timeout": aiohttp.ClientTimeout(total=15), "allow_redirects": False}
            if url.startswith(BULLETIN_URL)
            else {}
        )
        if kwargs != expected_kwargs:
            self.errors.append(f"Unexpected HTTP options for {url}: {kwargs}")
            raise AssertionError(self.errors[-1])
        if not self.pending or self.pending[0][0] != url:
            self.errors.append(f"Unexpected URL: {url}")
            raise AssertionError(self.errors[-1])
        return self.pending.pop(0)[1]


async def replay(scenario):
    """Run production async_update for each frame and return recorded evidence."""
    collector = collector_module.Collector(-12.463763, 130.844398)
    collector._warning_enrichment_enabled = (
        scenario in ENRICHMENT_SCENARIOS or scenario in CACHE_SCENARIOS
    )
    clock = ReplayClock()
    collector._warning_bulletin_cache = clock.cache()
    results = []
    for index, frame in enumerate(SCENARIOS[scenario]):
        clock.elapsed += frame.elapsed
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
            "bulletin_request_count_matches": sum(
                url.startswith(BULLETIN_URL) for url in session.requests
            )
            == len(frame.bulletins),
            "cache_matches": (
                collector._cache["warnings"]["data"] == frame.payload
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
                "bulletin_requests": sum(
                    url.startswith(BULLETIN_URL) for url in session.requests
                ),
                "checks": checks,
                "passed": all(checks.values()),
            }
        )
    return collector, results
