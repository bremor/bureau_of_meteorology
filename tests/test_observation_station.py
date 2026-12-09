"""Station selection regression tests independent of Home Assistant services."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    NewApiPayloadMapper,
)
from custom_components.bureau_of_meteorology.PyBoM.new_collector import (
    NewApiCollector,
)
from custom_components.bureau_of_meteorology.PyBoM.places import (
    observation_stations,
)


@pytest.fixture
def place():
    return {
        "id": "p1",
        "name": "Example",
        "coordinate": {"latitude": -27.4, "longitude": 153.0},
        "timezone": "Australia/Brisbane",
        "gridcells": {"forecast": {"x": 1, "y": 2}},
        "location_hierarchy": {
            "nearest": {"id": 12345, "name": "Nearest", "distance": 1000},
            "nearby": [
                {"id": "12345", "name": "Duplicate"},
                {"id": "23456", "name": "Preferred", "distance": 5000},
                {"id": "bad", "name": "Invalid"},
                {"id": "34567", "type": "place"},
                None,
            ],
        },
    }


def test_station_candidates_deduplicated(place):
    stations = observation_stations(place)
    assert list(stations) == ["12345", "23456"]
    assert stations["12345"]["name"] == "Nearest"


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize(
    ("selection", "expected", "name", "distance"),
    [
        ("auto", "12345", "Nearest", 1000),
        ("23456", "23456", "Preferred", 5000),
        ("45678", "45678", None, None),
    ],
)
async def test_station_selection_does_not_change_forecast_or_warning_location(
    place, selection, expected, name, distance, remote
):
    client = AsyncMock()
    client.place_details.return_value = {"place": place}
    client.latest_observations.return_value = {
        "obs": {"temp": {"dry_bulb_1min_cel": 20}}
    }
    client.warnings.return_value = {"warnings": []}
    client.daily_forecasts.return_value = {
        "fcst": {"daily": [{"date_utc": "2026-12-10"}]}
    }
    client.hourly_forecasts.return_value = {
        "fcst": [{"1hourly": [{"time_utc": "2026-12-10T00:00:00Z"}]}]
    }
    client.three_hourly_forecasts.return_value = {}
    client.astronomical_forecasts.return_value = {}
    override = {
        "gridcells": {"forecast": {"x": 3, "y": 4}},
        "timezone": "Australia/Brisbane",
    }
    collector = NewApiCollector(
        client,
        "p1",
        -27.4123,
        153.0123,
        selection,
        forecast_location=override if remote else None,
    )
    await collector.async_update()
    client.latest_observations.assert_awaited_once_with(expected)
    client.warnings.assert_awaited_once_with(153.0123, -27.4123)
    client.astronomical_forecasts.assert_awaited_once_with(153.0123, -27.4123)
    x, y = (3, 4) if remote else (1, 2)
    client.hourly_forecasts.assert_awaited_once_with(x, y, "Australia/Brisbane")
    client.daily_forecasts.assert_awaited_once_with(x, y, "Australia/Brisbane")
    client.search_coordinates.assert_not_awaited()
    assert collector.observations_data["data"]["station"] == {
        "bom_id": expected,
        "name": name,
        "distance": distance,
    }


def test_selected_station_distance_when_observation_identifies_station(place):
    selected = observation_stations(place)["23456"]
    result = NewApiPayloadMapper.observations_to_legacy(
        {"place": place},
        {
            "stn": {"identity": {"bom_stn_num": 23456, "bom_stn_name": "Preferred"}},
            "obs": {},
        },
        station=selected,
    )
    assert result["data"]["station"]["distance"] == 5000


@pytest.mark.asyncio
async def test_failed_pinned_station_does_not_fall_back(place):
    client = AsyncMock()
    client.place_details.return_value = {"place": place}
    client.latest_observations.return_value = {"invalid": True}
    client.warnings.return_value = {"warnings": []}
    client.daily_forecasts.return_value = {
        "fcst": {"daily": [{"date_utc": "2026-12-10"}]}
    }
    client.hourly_forecasts.return_value = {
        "fcst": [{"1hourly": [{"time_utc": "2026-12-10T00:00:00Z"}]}]
    }
    client.three_hourly_forecasts.return_value = {}
    client.astronomical_forecasts.return_value = {}
    collector = NewApiCollector(client, "p1", -27.4, 153.0, "23456")
    await collector.async_update()
    assert not collector.last_update_success
    assert collector.warnings_update_success
    assert client.latest_observations.await_args_list
    assert all(
        call.args == ("23456",) for call in client.latest_observations.await_args_list
    )
