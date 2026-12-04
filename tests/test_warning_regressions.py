"""Regression coverage for the existing BOM warning list and sensor."""

from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest

from custom_components.bureau_of_meteorology.PyBoM import collector as collector_module
from custom_components.bureau_of_meteorology.const import (
    ATTRIBUTION,
    COLLECTOR,
    COORDINATOR,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.sensor import WarningsSensor

# Synthetic Stage 0 fixtures, with independent URL expectations for Darwin.
BASE = "https://api.weather.bom.gov.au/v1/locations/qvv117"
WARNING_URL = BASE + "/warnings"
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


def warning_list(*warnings, timestamp="2026-01-01T00:00:00Z"):
    """Return a synthetic warning response, not captured BOM data."""
    return {
        "metadata": {"response_timestamp": timestamp, "copyright": "Synthetic fixture"},
        "data": list(warnings),
    }


class Response:
    """Minimal asynchronous HTTP response used by the collector."""

    def __init__(self, payload, failure=None):
        self.payload = payload
        self.failure = failure
        self.status = 503 if failure == "http" else 200

    async def __aenter__(self):
        if self.failure == "transport":
            raise aiohttp.ClientConnectionError("Synthetic offline failure")
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return deepcopy(self.payload)


@pytest.fixture
def collector():
    """Use an existing location so each test exercises the normal refresh."""
    instance = collector_module.Collector(-12.463763, 130.844398)
    instance.locations_data = {"data": {"timezone": "Australia/Darwin"}}
    return instance


@pytest.fixture
def refresh(collector, monkeypatch):
    """Exercise the real refresh, replacing HTTP and retry sleeps only."""
    monkeypatch.setattr(collector_module.asyncio, "sleep", AsyncMock())

    async def run(payload, failure=None):
        requests = Counter()
        responses = {
            BASE + "/observations": {"data": {"wind": None, "gust": None}},
            BASE + "/forecasts/daily": {"data": []},
            BASE + "/forecasts/hourly": {"data": []},
            WARNING_URL: payload,
        }

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            def get(self, url, **kwargs):
                requests[url] += 1
                warning_failure = failure if url == WARNING_URL else None
                return Response(responses[url], warning_failure)

        monkeypatch.setattr(
            collector_module.aiohttp, "ClientSession", lambda **kwargs: Session()
        )
        await collector.async_update(no_throttle=True)

        expected = Counter(url for url in responses if url != BASE)
        expected[WARNING_URL] = 3 if failure else 1
        assert requests == expected

    return run


def warning_sensor(collector):
    return WarningsSensor(
        {
            COLLECTOR: collector,
            COORDINATOR: SimpleNamespace(last_update_success=True),
        },
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )


def assert_sensor_contract(sensor, payload):
    assert sensor.state == len(payload["data"])
    assert sensor.extra_state_attributes == {
        **payload["metadata"],
        "warnings": payload["data"],
        "attribution": ATTRIBUTION,
    }


@pytest.mark.asyncio
async def test_warning_list_lifecycle(collector, refresh):
    """Keep the base envelope, ordering, revision and resolved warning count."""
    sensor = warning_sensor(collector)
    revision = "2026-01-01T01:00:00Z"
    updated = {**FLOOD, "issue_time": revision, "phase": "renewal"}
    for payload in (
        warning_list(),
        warning_list(FLOOD),
        warning_list(FLOOD, STORM),
        warning_list(updated, timestamp=revision),
        warning_list(timestamp="2026-01-01T02:00:00Z"),
    ):
        await refresh(payload)
        assert collector.warnings_data == payload
        assert_sensor_contract(sensor, payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["http", "transport"])
@pytest.mark.parametrize("warm_cache", [False, True], ids=["cold", "warm"])
async def test_warning_request_failure_and_recovery(
    collector, refresh, failure, warm_cache
):
    """Failed requests must not clear warnings or prevent a later update."""
    previous = warning_list(FLOOD) if warm_cache else None
    if warm_cache:
        await refresh(previous)

    await refresh(None, failure)
    assert collector.warnings_data == previous
    if warm_cache:
        assert_sensor_contract(warning_sensor(collector), previous)

    # A successful empty list is distinct from a failed request.
    recovered = warning_list(timestamp="2026-01-01T01:00:00Z")
    await refresh(recovered)
    assert collector.warnings_data == recovered
    assert_sensor_contract(warning_sensor(collector), recovered)


@pytest.mark.asyncio
async def test_warning_sensor_uses_coordinator_availability(collector):
    """Retain the sensor's inherited coordinator availability contract."""
    sensor = warning_sensor(collector)
    assert sensor.available is True
    sensor.coordinator.last_update_success = False
    assert sensor.available is False
    sensor.coordinator.last_update_success = True
    assert sensor.available is True
