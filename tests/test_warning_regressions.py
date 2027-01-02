"""Regression coverage for the warning entity on the active data path."""

from types import SimpleNamespace

import aiohttp
import pytest

from custom_components.bureau_of_meteorology.const import (
    ATTRIBUTION,
    COLLECTOR,
    COORDINATOR,
    OBSERVATION_SENSOR_TYPES,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError
from custom_components.bureau_of_meteorology.PyBoM.new_collector import NewApiCollector
from custom_components.bureau_of_meteorology.sensor import (
    ObservationSensor,
    WarningsSensor,
)
from tests.test_new_collector import FakeApiClient


def test_warning_sensor_exposes_new_api_payload_and_availability():
    warnings = [{"id": "warning-1", "title": "Synthetic warning"}]
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={
            "metadata": {"source": "synthetic"},
            "data": warnings,
        },
    )
    coordinator = SimpleNamespace(last_update_success=True, data={"warnings": 1})
    sensor = WarningsSensor(
        {COLLECTOR: collector, COORDINATOR: coordinator},
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )

    assert sensor.available is True
    assert sensor.state == 1
    assert sensor.native_value == 1
    assert sensor.extra_state_attributes == {
        "source": "synthetic",
        "warnings": warnings,
        "attribution": ATTRIBUTION,
    }

    collector.warnings_update_success = False
    assert sensor.available is False
    collector.warnings_update_success = True
    collector.last_update_success = False
    assert sensor.available is False
    collector.last_update_success = True
    coordinator.last_update_success = False
    assert sensor.available is False


def _attach_write_counter(sensor):
    writes = 0

    def _write():
        nonlocal writes
        writes += 1

    sensor.async_write_ha_state = _write
    return lambda: writes


@pytest.mark.parametrize(
    ("warnings", "expected_state"),
    [
        ([{"id": "warning-1", "title": "Synthetic warning"}], 1),
        ([], 0),
        ([{"id": "warning-2", "phase": "cancelled"}], 1),
    ],
)
def test_warning_sensor_publishes_response_timestamp_only_updates(
    warnings, expected_state
):
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={
            "metadata": {"response_timestamp": "2027-01-01T00:00:00+00:00"},
            "data": warnings,
        },
    )
    coordinator = SimpleNamespace(
        last_update_success=True, data={"warnings": expected_state}
    )
    sensor = WarningsSensor(
        {COLLECTOR: collector, COORDINATOR: coordinator},
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    writes = _attach_write_counter(sensor)

    sensor._update_callback()
    assert writes() == 1
    assert sensor.state == expected_state

    sensor._update_callback()
    assert writes() == 1

    collector.warnings_data = {
        "metadata": {"response_timestamp": "2027-01-01T00:10:00+00:00"},
        "data": warnings,
    }
    sensor._update_callback()
    assert writes() == 2


def test_observation_sensor_still_deduplicates_response_timestamp_only_updates():
    collector = SimpleNamespace(
        last_update_success=True,
        locations_data={"data": {"timezone": "Australia/Sydney"}},
        observations_data={
            "metadata": {"response_timestamp": "2027-01-01T00:00:00+00:00"},
            "data": {"humidity": 55},
        },
    )
    coordinator = SimpleNamespace(last_update_success=True, data={})
    hum_desc = next(desc for desc in OBSERVATION_SENSOR_TYPES if desc.key == "humidity")
    sensor = ObservationSensor(
        {COLLECTOR: collector, COORDINATOR: coordinator},
        "Test",
        "humidity",
        hum_desc,
    )
    writes = _attach_write_counter(sensor)

    sensor._update_callback()
    assert writes() == 1

    collector.observations_data = {
        "metadata": {"response_timestamp": "2027-01-01T00:10:00+00:00"},
        "data": {"humidity": 55},
    }
    sensor._update_callback()
    assert writes() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        aiohttp.ClientConnectionError("network down"),
        BoMApiError(429, "https://api.bom.gov.au/apikey/v1/warnings/list"),
    ],
)
async def test_warning_timestamp_holds_on_failed_or_throttled_refresh_then_recovers(
    monkeypatch, error
):
    tick = 0

    def _next_timestamp():
        nonlocal tick
        tick += 1
        return f"2027-01-01T00:{tick:02d}:00+00:00"

    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.api_client.NewApiPayloadMapper._timestamp",
        staticmethod(_next_timestamp),
    )

    async def _noop_sleep(_delay):
        return None

    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        _noop_sleep,
    )

    class FlakyWarningsClient(FakeApiClient):
        def __init__(self):
            super().__init__()
            self.fail_with = None

        async def warnings(self, longitude, latitude):
            if self.fail_with is not None:
                raise self.fail_with
            return {"warnings": [{"id": "warning-1"}]}

    client = FlakyWarningsClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    coordinator = SimpleNamespace(last_update_success=True, data={})
    sensor = WarningsSensor(
        {COLLECTOR: collector, COORDINATOR: coordinator},
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    writes = _attach_write_counter(sensor)

    clock = 100.0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time.monotonic",
        lambda: clock,
    )

    await collector.async_update()
    initial_ts = collector.warnings_data["metadata"]["response_timestamp"]
    assert sensor.available is True
    sensor._update_callback()
    assert writes() == 1
    assert sensor.extra_state_attributes["response_timestamp"] == initial_ts

    # Throttled refresh within MIN_UPDATE_INTERVAL does not advance timestamp.
    clock += 1.0
    await collector.async_update()
    assert sensor.available is True
    assert collector.warnings_data["metadata"]["response_timestamp"] == initial_ts
    sensor._update_callback()
    assert writes() == 1

    # Failed or HTTP 429 refresh past MIN_UPDATE_INTERVAL holds timestamp.
    clock += 600.0
    client.fail_with = error
    await collector.async_update()
    assert sensor.available is False
    assert collector.warnings_data["metadata"]["response_timestamp"] == initial_ts
    sensor._update_callback()
    assert writes() == 2

    clock += 600.0
    client.fail_with = None
    await collector.async_update()
    recovered_ts = collector.warnings_data["metadata"]["response_timestamp"]
    assert sensor.available is True
    assert recovered_ts != initial_ts
    sensor._update_callback()
    assert writes() == 3
    assert sensor.extra_state_attributes["response_timestamp"] == recovered_ts
