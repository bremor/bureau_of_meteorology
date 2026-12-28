"""Tests for the active collector backed by BoM's newer API."""

import asyncio
import copy
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import aiohttp
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.const import WARNING_SENSOR_TYPES
from custom_components.bureau_of_meteorology.PyBoM import api_client
from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    PLACE_AUTOCOMPLETE_FILTER,
    BoMApiError,
    NewApiClient,
    NewApiPayloadMapper,
)
from custom_components.bureau_of_meteorology.PyBoM.new_collector import (
    MAX_OPTIONAL_CACHE_AGE,
    MAX_RETRIES,
    NewApiCollector,
)
from custom_components.bureau_of_meteorology.sensor import WarningsSensor


class FakeApiClient(NewApiClient):
    def __init__(self):
        self.fail_observations = False

    async def place_details(
        self,
        place_id,
        *,
        filter=PLACE_AUTOCOMPLETE_FILTER,
        radius=100000,
        nearby_limit=10,
    ):
        return {
            "place": {
                "id": "p1",
                "name": "Darwin",
                "timezone": "Australia/Darwin",
                "coordinate": {"latitude": -12.46, "longitude": 130.84},
                "gridcells": {"forecast": {"x": 316, "y": 651}},
                "location_hierarchy": {
                    "nearest": {"id": 14015, "name": "Darwin Airport"},
                    "metropolitan": [{"aac": "NT_ME001"}],
                    "precis_fcst": {"aac": "NT_PT001"},
                },
            }
        }

    async def latest_observations(self, station_id):
        assert station_id == "14015"
        if self.fail_observations:
            raise aiohttp.ClientConnectionError("offline")
        return {
            "stn": {
                "identity": {
                    "bom_stn_num": 14015,
                    "bom_stn_name": "Darwin Airport",
                }
            },
            "obs": {
                # A minute old: datetime.now() can read slightly ahead of
                # time.time() on Windows, which made a "now" reading look
                # like a future observation and fail eligibility.
                "datetime_utc": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
                "temp": {
                    "dry_bulb_1min_cel": 23.6,
                    "apparent_1min_cel": 25.25,
                    "rel_hum_percent": 80,
                    "dry_bulb_max_cel": 30.1,
                    "dry_bulb_min_cel": 21.2,
                },
                "wind": {
                    "speed_10m_mps": 2,
                    "dirn_10m_ord": "W",
                    "gust_speed_10m_max_mps": 4,
                },
                "precip": {"since_0900lct_total_mm": 1.2},
            },
        }

    async def daily_forecasts(self, x, y, timezone):
        return {
            "meta": {"issue_time_utc": "2026-07-21T10:33:26Z"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {
                                "temp_max_cel": 30.5,
                                "temp_min_cel": 21.2,
                                "weather": {"icon_code": 1},
                                "precip": {
                                    "exceeding_75percentchance_total_mm": 1.8,
                                    "exceeding_25percentchance_total_mm": 4.2,
                                    "any_probability_percent": 60,
                                },
                                "radiation": {"uv_clear_sky_max_code": 7.4},
                            }
                        },
                    }
                ]
            },
        }

    async def hourly_forecasts(self, x, y, timezone):
        return {
            "meta": {"local_timezone": "Australia/Darwin"},
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-07-22T00:00:00Z",
                            "atm": {
                                "surf_air": {
                                    "temp_cel": 22.25,
                                    "hum_relative_percent": 80,
                                    "wind": {
                                        "speed_10m_avg_mps": 3,
                                        "dirn_10m_deg_t": 225,
                                        "gust_speed_10m_max_mps": 4,
                                    },
                                }
                            },
                        }
                    ]
                }
            ],
        }

    async def three_hourly_forecasts(self, x, y, timezone):
        return {
            "fcst": [
                {
                    "3hourly": [
                        {
                            "start_time_utc": "2026-07-22T00:00:00Z",
                            "end_time_utc": "2026-07-22T03:00:00Z",
                            "atm": {
                                "surf_air": {
                                    "weather": {"icon_code": 12},
                                    "precip": {
                                        "exceeding_75percentchance_total_mm": 1,
                                        "exceeding_25percentchance_total_mm": 5,
                                        "precip_any_probability_percent": 50,
                                    },
                                }
                            },
                        }
                    ]
                }
            ]
        }

    async def astronomical_forecasts(self, longitude, latitude):
        return {
            "meta": {"local_timezone": "Australia/Darwin"},
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "astro": {
                            "sunrise_utc": "2026-07-21T21:00:00Z",
                            "sunset_utc": "2026-07-22T08:00:00Z",
                        },
                    }
                ]
            },
        }

    async def forecast_texts(self, aac, timezone):
        assert aac == ["NT_ME001", "NT_PT001"]
        return {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {
                                "weather": {"locality_text": "Sunny in Darwin"}
                            }
                        },
                        "terr": {"surf_land": {"fire_danger": {"rating": "High"}}},
                    },
                    {
                        "date_utc": "2026-07-22",
                        "atm": {"surf_air": {"weather": {"precis_text": "Fine"}}},
                    },
                ]
            }
        }

    async def warnings(self, longitude, latitude):
        return {"warnings": [{"id": "warning-1"}]}


@pytest.mark.asyncio
async def test_new_collector_loads_and_maps_all_active_data():
    collector = NewApiCollector(FakeApiClient(), "p1", -12.46, 130.84)

    state = await collector.async_update()

    assert collector.last_update_success is True
    assert collector.locations_data is not None
    assert collector.locations_data["data"]["name"] == "Darwin"
    assert collector.observations_data["data"]["temp"] == 23.6
    assert collector.observations_data["data"]["wind_speed_kilometre"] == 7
    assert collector.daily_forecasts_data["data"][0]["extended_text"] == (
        "Sunny in Darwin"
    )
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Fine"
    assert collector.daily_forecasts_data["data"][0]["fire_danger"] == "High"
    assert collector.hourly_forecasts_data["data"][0]["icon_descriptor"] == "rain"
    assert collector.warnings_data["data"] == [{"id": "warning-1", "icon": "mdi:alert"}]
    assert state["temp"] == 23.6
    assert state["temp_feels_like"] == 25.3
    assert collector.observations_data["data"]["max_temp"]["value"] == 30.1
    assert collector.observations_data["data"]["min_temp"]["value"] == 21.2
    assert collector.daily_forecasts_data["data"][0]["temp_max"] == 31
    assert collector.daily_forecasts_data["data"][0]["temp_min"] == 21
    assert collector.hourly_forecasts_data["data"][0]["temp"] == 22
    assert state["warnings"] == 1
    assert {
        key: state[key]
        for key in (
            "wind_direction",
            "wind_speed_kilometre",
            "wind_speed_knot",
            "gust_speed_kilometre",
            "gust_speed_knot",
        )
    } == {
        "wind_direction": "W",
        "wind_speed_kilometre": 7,
        "wind_speed_knot": 4,
        "gust_speed_kilometre": 14,
        "gust_speed_knot": 8,
    }


@pytest.mark.asyncio
async def test_automatic_station_and_location_requests_remain_independent():
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "Alternative", "distance": 1000}
    ]
    client.place_details = AsyncMock(return_value=details)
    for method in (
        "latest_observations",
        "daily_forecasts",
        "hourly_forecasts",
        "three_hourly_forecasts",
        "astronomical_forecasts",
        "forecast_texts",
        "warnings",
    ):
        setattr(client, method, AsyncMock(wraps=getattr(client, method)))
    client.latest_observations_list = AsyncMock()
    # Entry coordinates deliberately differ from the canonical place coordinates.
    collector = NewApiCollector(client, "p1", -12.40, 130.90)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    client.place_details.assert_awaited_once_with("p1")
    client.latest_observations.assert_awaited_once_with("14015")
    client.latest_observations_list.assert_not_awaited()
    for method in ("daily_forecasts", "hourly_forecasts", "three_hourly_forecasts"):
        getattr(client, method).assert_awaited_once_with(316, 651, "Australia/Darwin")
    client.forecast_texts.assert_awaited_once_with(
        ["NT_ME001", "NT_PT001"], "Australia/Darwin"
    )
    client.warnings.assert_awaited_once_with(130.90, -12.40)
    client.astronomical_forecasts.assert_awaited_once_with(130.90, -12.40)


@pytest.mark.asyncio
async def test_nearest_404_selects_closest_available_station_and_recovers():
    client = FakeApiClient()
    details = await client.place_details("p1")
    hierarchy = details["place"]["location_hierarchy"]
    hierarchy["nearest"] = {"id": "23034", "name": "Nearest", "distance": 100}
    hierarchy["nearby"] = [
        {"id": "23034", "name": "Duplicate", "distance": 100},
        {"id": "023154", "name": "First", "distance": 120},
        {"id": "23000", "name": "Second", "distance": 140},
    ]
    client.place_details = AsyncMock(return_value=details)
    original = await client.latest_observations("14015")
    original["stn"]["identity"] = {"bom_stn_num": 23034, "bom_stn_name": "Nearest"}
    first = copy.deepcopy(original)
    first["stn"]["identity"] = {"bom_stn_num": 23154, "bom_stn_name": "First"}
    first["obs"]["temp"]["dry_bulb_1min_cel"] = 20.0
    second = copy.deepcopy(original)
    second["stn"]["identity"] = {"bom_stn_num": 23000, "bom_stn_name": "Second"}
    client.latest_observations = AsyncMock(
        side_effect=[BoMApiError(404, "observations"), original]
    )
    client.latest_observations_list = AsyncMock(
        return_value={"obs_list": [second, first]}
    )
    client.warnings = AsyncMock(wraps=client.warnings)
    client.daily_forecasts = AsyncMock(wraps=client.daily_forecasts)
    client.hourly_forecasts = AsyncMock(wraps=client.hourly_forecasts)
    collector = NewApiCollector(client, "p1", -12.40, 130.90)

    await collector.async_update()

    client.latest_observations_list.assert_awaited_once_with(["023154", "23000"])
    assert collector.last_update_success is True
    assert collector.observations_data["data"]["temp"] == 20.0
    assert collector.observations_data["data"]["station"] == {
        "bom_id": "23154",
        "name": "First",
        "distance": 120,
    }

    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"] == {
        "bom_id": "23034",
        "name": "Nearest",
        "distance": 100,
    }
    assert client.latest_observations.await_count == 2
    client.latest_observations.assert_awaited_with("23034")
    assert client.latest_observations_list.await_count == 1
    assert client.warnings.await_args_list == [
        call(130.90, -12.40),
        call(130.90, -12.40),
    ]
    for method in (client.daily_forecasts, client.hourly_forecasts):
        assert method.await_args_list == [
            call(316, 651, "Australia/Darwin"),
            call(316, 651, "Australia/Darwin"),
        ]


async def _preferred_station_client():
    client = FakeApiClient()
    details = await client.place_details("p1")
    hierarchy = details["place"]["location_hierarchy"]
    hierarchy["nearby"] = [
        {"id": "014015", "name": "Duplicate nearest", "distance": 100},
        {"id": "014016", "name": "Preferred", "distance": 120},
        {"id": "14016", "name": "Duplicate preferred", "distance": 120},
        {"id": "14017", "name": "Alternative", "distance": 140},
    ]
    client.place_details = AsyncMock(return_value=details)
    nearest = await client.latest_observations("14015")
    preferred = copy.deepcopy(nearest)
    preferred["stn"]["identity"] = {"bom_stn_num": 14016, "bom_stn_name": "Preferred"}
    preferred["obs"]["temp"]["dry_bulb_1min_cel"] = 19.0
    alternative = copy.deepcopy(nearest)
    alternative["stn"]["identity"] = {"bom_stn_num": 14017}
    client.latest_observations = AsyncMock(return_value=preferred)
    client.latest_observations_list = AsyncMock(
        return_value={"obs_list": [alternative, nearest]}
    )
    return client, preferred


@pytest.mark.asyncio
async def test_preferred_station_is_used_without_extra_requests():
    client, _ = await _preferred_station_client()
    client.warnings = AsyncMock(wraps=client.warnings)
    for method in (
        "daily_forecasts",
        "hourly_forecasts",
        "three_hourly_forecasts",
        "astronomical_forecasts",
        "forecast_texts",
    ):
        setattr(client, method, AsyncMock(wraps=getattr(client, method)))
    collector = NewApiCollector(client, "p1", -12.40, 130.90, station_id="14016")

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.station_id == "14016"
    assert collector.observations_data["data"]["temp"] == 19.0
    assert collector.observations_data["data"]["station"] == {
        "bom_id": "14016",
        "name": "Preferred",
        "distance": 120,
    }
    client.latest_observations.assert_awaited_once_with("014016")
    client.latest_observations_list.assert_not_awaited()
    client.warnings.assert_awaited_once_with(130.90, -12.40)
    client.astronomical_forecasts.assert_awaited_once_with(130.90, -12.40)
    for method in ("daily_forecasts", "hourly_forecasts", "three_hourly_forecasts"):
        getattr(client, method).assert_awaited_once_with(316, 651, "Australia/Darwin")
    client.forecast_texts.assert_awaited_once_with(
        ["NT_ME001", "NT_PT001"], "Australia/Darwin"
    )


@pytest.mark.asyncio
async def test_saved_forecast_grid_and_automatic_station_keep_locations_independent(
    monkeypatch,
):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            now = datetime(2026, 7, 21, 14, 15, tzinfo=UTC)
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(api_client, "datetime", FrozenDateTime)
    client, _ = await _preferred_station_client()
    hourly = await client.hourly_forecasts(320, 655, "Australia/Brisbane")
    astronomy = await client.astronomical_forecasts(130.90, -12.40)
    hourly["meta"]["local_timezone"] = "Australia/Brisbane"
    for method in (
        "daily_forecasts",
        "three_hourly_forecasts",
        "forecast_texts",
        "warnings",
    ):
        setattr(client, method, AsyncMock(wraps=getattr(client, method)))
    client.hourly_forecasts = AsyncMock(return_value=hourly)
    client.astronomical_forecasts = AsyncMock(return_value=astronomy)
    forecast = {
        "gridcells": {"forecast": {"x": 320, "y": 655}},
        "timezone": "Australia/Brisbane",
    }
    canonical = copy.deepcopy(client.place_details.return_value)
    collector = NewApiCollector(
        client,
        "p1",
        -12.40,
        130.90,
        automatic_station_id="14016",
        forecast_location=forecast,
    )
    # The collector owns a validated snapshot rather than the caller's dict.
    forecast["gridcells"]["forecast"]["x"] = 999

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.station_id == "auto"
    assert collector.automatic_station_id == "14016"
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    client.latest_observations.assert_awaited_once_with("014016")
    client.latest_observations_list.assert_not_awaited()
    client.place_details.assert_awaited_once_with("p1")
    for method in ("daily_forecasts", "hourly_forecasts", "three_hourly_forecasts"):
        getattr(client, method).assert_awaited_once_with(320, 655, "Australia/Brisbane")
    client.forecast_texts.assert_awaited_once_with(
        ["NT_ME001", "NT_PT001"], "Australia/Brisbane"
    )
    client.warnings.assert_awaited_once_with(130.90, -12.40)
    client.astronomical_forecasts.assert_awaited_once_with(130.90, -12.40)
    assert collector.place_details == canonical
    assert client.place_details.return_value == canonical
    assert collector.locations_data["data"]["timezone"] == "Australia/Brisbane"
    assert collector.locations_data["data"]["latitude"] == -12.40
    assert collector.locations_data["data"]["longitude"] == 130.90
    assert collector.locations_data["data"]["name"] == "Darwin"
    today = collector.daily_forecasts_data["data"][0]
    assert today["current_icon_descriptor"] == "clear"
    assert today["icon_descriptor"] == "sunny"


@pytest.mark.asyncio
async def test_manual_station_takes_precedence_over_saved_automatic_station():
    client, _ = await _preferred_station_client()
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, station_id="14016", automatic_station_id="14017"
    )

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    client.latest_observations.assert_awaited_once_with("014016")
    client.latest_observations_list.assert_not_awaited()
    assert collector.automatic_station_id == "14017"


@pytest.mark.asyncio
async def test_saved_automatic_station_falls_back_and_recovers():
    client, preferred = await _preferred_station_client()
    client.latest_observations.side_effect = [
        BoMApiError(404, "observations"),
        preferred,
    ]
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, automatic_station_id="14016"
    )

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14015"
    client.latest_observations_list.assert_awaited_once_with(["14015", "14017"])
    assert collector.station_id == "auto"
    assert collector.automatic_station_id == "14016"

    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    assert client.latest_observations.await_args_list == [call("014016")] * 2
    assert client.latest_observations_list.await_count == 1
    assert collector.station_id == "auto"
    assert collector.automatic_station_id == "14016"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["404", "stale", "invalid"])
async def test_preferred_station_falls_back_and_recovers(failure, monkeypatch):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client, preferred = await _preferred_station_client()
    unavailable = copy.deepcopy(preferred)
    if failure == "404":
        unavailable = BoMApiError(404, "observations")
    elif failure == "stale":
        unavailable["obs"]["datetime_utc"] = (
            datetime.now(UTC) - timedelta(minutes=31)
        ).isoformat()
    else:
        unavailable["obs"]["temp"]["dry_bulb_1min_cel"] = None
    client.latest_observations.side_effect = [unavailable, preferred, preferred]
    collector = NewApiCollector(client, "p1", -12.46, 130.84, station_id="14016")

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.station_id == "14016"
    expected_station = "14016" if failure in ("stale", "invalid") else "14015"
    assert collector.observations_data["data"]["station"]["bom_id"] == expected_station
    if failure == "404":
        client.latest_observations_list.assert_awaited_once_with(["14015", "14017"])
    else:
        client.latest_observations_list.assert_not_awaited()

    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.station_id == "14016"
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    assert client.latest_observations.await_args_list == (
        [call("014016")] * (3 if failure in ("stale", "invalid") else 2)
    )
    assert client.latest_observations_list.await_count == (1 if failure == "404" else 0)


@pytest.mark.asyncio
async def test_saved_preferred_station_missing_from_place_can_recover():
    client, preferred = await _preferred_station_client()
    hierarchy = client.place_details.return_value["place"]["location_hierarchy"]
    hierarchy["nearby"] = [{"id": "14017"}]
    client.latest_observations.side_effect = [
        BoMApiError(404, "observations"),
        preferred,
    ]
    collector = NewApiCollector(client, "p1", -12.46, 130.84, station_id="14016")

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14015"
    client.latest_observations_list.assert_awaited_once_with(["14015", "14017"])

    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.station_id == "14016"
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    assert client.latest_observations.await_args_list == [call("14016")] * 2


@pytest.mark.asyncio
async def test_preferred_station_works_without_nearest_station():
    client, _ = await _preferred_station_client()
    hierarchy = client.place_details.return_value["place"]["location_hierarchy"]
    hierarchy.pop("nearest")
    collector = NewApiCollector(client, "p1", -12.46, 130.84, station_id="14016")

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    client.latest_observations.assert_awaited_once_with("014016")
    client.latest_observations_list.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeated_primary_404_warns_once_until_station_recovers(caplog):
    client = FakeApiClient()
    original = await client.latest_observations("14015")
    missing = BoMApiError(404, "observations")
    client.latest_observations = AsyncMock(
        side_effect=[missing, missing, original, missing]
    )
    client.latest_observations_list = AsyncMock(return_value={"obs_list": []})
    collector = NewApiCollector(client, "p1", -12.40, 130.90)

    def warnings_404():
        return [
            record
            for record in caplog.records
            if record.levelname == "WARNING" and "returned 404" in record.message
        ]

    caplog.set_level("DEBUG")
    for expected in (1, 1, 1, 2):
        collector._last_update = 0
        await collector.async_update()
        assert len(warnings_404()) == expected
    assert any(
        record.levelname == "DEBUG" and "returned 404" in record.message
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_stale_answer_ends_a_404_outage(caplog, monkeypatch):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client = FakeApiClient()
    stale = await client.latest_observations("14015")
    stale["obs"]["datetime_utc"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    missing = BoMApiError(404, "observations")
    client.latest_observations = AsyncMock(
        side_effect=[missing, *[stale] * MAX_RETRIES, missing]
    )
    client.latest_observations_list = AsyncMock(return_value={"obs_list": []})
    collector = NewApiCollector(client, "p1", -12.40, 130.90)

    for _ in range(3):
        collector._last_update = 0
        await collector.async_update()

    assert (
        len(
            [
                record
                for record in caplog.records
                if record.levelname == "WARNING" and "returned 404" in record.message
            ]
        )
        == 2
    )


@pytest.mark.asyncio
async def test_preferred_station_failure_preserves_cache():
    client, _ = await _preferred_station_client()
    collector = NewApiCollector(client, "p1", -12.46, 130.84, station_id="14016")
    await collector.async_update()
    previous = copy.deepcopy(collector.observations_data)
    client.latest_observations.side_effect = BoMApiError(404, "observations")
    client.latest_observations_list.return_value = {"obs_list": []}
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.station_id == "14016"
    assert collector.observations_data == previous
    client.latest_observations_list.assert_awaited_once_with(["14015", "14017"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("age", "temperature", "eligible"),
    [
        (timedelta(minutes=30), 0.0, True),
        (timedelta(minutes=30, seconds=1), 20.0, False),
        (timedelta(seconds=-1), 20.0, True),
        (timedelta(minutes=-5), 20.0, True),
        (timedelta(minutes=-12), 20.0, True),
        (timedelta(minutes=-12, seconds=-1), 20.0, False),
        (None, 20.0, False),
        (timedelta(), None, False),
        (timedelta(), "20", False),
        (timedelta(), float("nan"), False),
        (timedelta(), True, False),
    ],
)
async def test_nearest_observation_requires_recent_numeric_temperature(
    age, temperature, eligible, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    now = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time.time",
        lambda: now.timestamp(),
    )
    client = FakeApiClient()
    observation = await client.latest_observations("14015")
    observation["obs"]["datetime_utc"] = (
        (now - age).isoformat() if age is not None else None
    )
    observation["obs"]["temp"]["dry_bulb_1min_cel"] = temperature
    client.latest_observations = AsyncMock(return_value=observation)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is eligible


@pytest.mark.asyncio
async def test_malformed_nearest_observation_retries_and_recovers(monkeypatch):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client = FakeApiClient()
    malformed = await client.latest_observations("14015")
    malformed["obs"]["temp"]["dry_bulb_1min_cel"] = "not a number"
    valid = await client.latest_observations("14015")
    client.latest_observations = AsyncMock(side_effect=[malformed, valid])
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["temp"] == 23.6
    assert client.latest_observations.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "reason", "age"),
    [
        ("obs", None, "obs is missing or not an object", "unknown"),
        ("wind", [], "obs.wind is not an object or null", "60.0 seconds"),
        (
            "temperature",
            "private-payload-value",
            "obs.temp.dry_bulb_1min_cel is not a finite number or null",
            "60.0 seconds",
        ),
        (
            "temperature",
            None,
            "obs.temp.dry_bulb_1min_cel is missing or null",
            "60.0 seconds",
        ),
        (
            "datetime_utc",
            "invalid",
            "obs.datetime_utc is missing or invalid",
            "unknown",
        ),
        (
            "datetime_utc",
            "2026-12-09T23:29:59+00:00",
            "observation is older than 1800 seconds",
            "1801.0 seconds",
        ),
        (
            "datetime_utc",
            "2026-12-10T00:12:01+00:00",
            "observation timestamp is in the future",
            "-721.0 seconds",
        ),
        (
            "station",
            {"identity": []},
            "stn.identity is not an object or null",
            "60.0 seconds",
        ),
    ],
)
async def test_observation_rejection_logs_reason_and_age(
    field, value, reason, age, monkeypatch, caplog
):
    now = datetime(2026, 12, 10, tzinfo=UTC)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time.time",
        lambda: now.timestamp(),
    )
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client = FakeApiClient()
    payload = await client.latest_observations("14015")
    payload["obs"]["datetime_utc"] = "2026-12-09T23:59:00+00:00"
    if field == "obs":
        payload["obs"] = value
    elif field == "station":
        payload["stn"] = value
    elif field == "temperature":
        payload["obs"]["temp"]["dry_bulb_1min_cel"] = value
    else:
        payload["obs"][field] = value
    client.latest_observations = AsyncMock(return_value=payload)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is False
    assert f"rejected: {reason} (age: {age};" in caplog.text
    assert "private-payload-value" not in caplog.text
    assert "no usable observation was selected" in caplog.text
    assert "observations_14015 response is malformed or incomplete" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("nearby", "details"),
    [
        (None, "candidate list missing"),
        ("invalid", "candidate list is not a list"),
        ([], "0 entries, 0 invalid, 0 matching the primary station"),
        (
            [None, {}, {"id": "014015"}],
            "3 entries, 2 invalid, 1 matching the primary station",
        ),
    ],
)
async def test_no_alternative_station_logs_candidate_summary(nearby, details, caplog):
    client = FakeApiClient()
    client.latest_observations = AsyncMock(side_effect=BoMApiError(404, "observations"))
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    assert await collector._request_observations({"id": "14015"}, nearby) == {}

    assert "observations for station 14015 returned 404" in caplog.text
    assert f"has no alternative stations ({details})" in caplog.text


@pytest.mark.asyncio
async def test_stale_nearest_uses_fresh_fallback(monkeypatch):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "Nearby", "distance": 120}
    ]
    client.place_details = AsyncMock(return_value=details)
    nearest = await client.latest_observations("14015")
    fallback = copy.deepcopy(nearest)
    fallback["stn"]["identity"]["bom_stn_num"] = 14016
    fallback["stn"]["identity"]["bom_stn_name"] = "Nearby"
    nearest["obs"]["datetime_utc"] = (
        datetime.now(UTC) - timedelta(minutes=31)
    ).isoformat()
    client.latest_observations = AsyncMock(return_value=nearest)
    client.latest_observations_list = AsyncMock(return_value={"obs_list": [fallback]})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"


@pytest.mark.asyncio
async def test_batch_ignores_stale_and_unmatched_observations():
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "First", "distance": 120},
        {"id": "14017", "name": "Second", "distance": 140},
    ]
    client.place_details = AsyncMock(return_value=details)
    original = await client.latest_observations("14015")
    stale = copy.deepcopy(original)
    stale["stn"]["identity"]["bom_stn_num"] = 14016
    stale["obs"]["datetime_utc"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    unmatched = copy.deepcopy(original)
    unmatched["stn"]["identity"]["bom_stn_num"] = 14999
    valid = copy.deepcopy(original)
    valid["stn"]["identity"] = {"bom_stn_num": 14017}
    client.latest_observations = AsyncMock(side_effect=BoMApiError(404, "observations"))
    client.latest_observations_list = AsyncMock(
        return_value={"obs_list": [stale, unmatched, None, valid]}
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"] == {
        "bom_id": "14017",
        "name": "Second",
        "distance": 140,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [{"obs_list": []}, {"obs_list": "invalid"}, {}])
async def test_missing_batch_observation_preserves_cache_and_reports_failure(
    batch, monkeypatch
):
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "Nearby", "distance": 120}
    ]
    client.place_details = AsyncMock(return_value=details)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_observations = copy.deepcopy(collector.observations_data)
    client.latest_observations = AsyncMock(side_effect=BoMApiError(404, "observations"))
    client.latest_observations_list = AsyncMock(return_value=batch)
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.observations_data == cached_observations


@pytest.mark.asyncio
async def test_failed_batch_preserves_cached_fallback_station(monkeypatch, caplog):
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "Nearby", "distance": 120}
    ]
    client.place_details = AsyncMock(return_value=details)
    fallback = await client.latest_observations("14015")
    fallback["stn"]["identity"] = {"bom_stn_num": 14016}
    client.latest_observations = AsyncMock(side_effect=BoMApiError(404, "observations"))
    client.latest_observations_list = AsyncMock(return_value={"obs_list": [fallback]})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_observations = copy.deepcopy(collector.observations_data)
    client.latest_observations_list = AsyncMock(
        side_effect=BoMApiError(404, "batch observations")
    )
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.observations_data == cached_observations
    assert collector.observations_data["data"]["station"]["bom_id"] == "14016"
    assert "batch observations returned HTTP 404" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [aiohttp.ClientConnectionError("offline"), BoMApiError(503, "api")]
)
@pytest.mark.parametrize("station_id", ["auto", "14016"])
async def test_transport_failure_does_not_try_another_station(
    error, monkeypatch, station_id
):
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [{"id": "14016"}]
    client.place_details = AsyncMock(return_value=details)
    client.latest_observations = AsyncMock(side_effect=error)
    client.latest_observations_list = AsyncMock()
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84, station_id=station_id)

    await collector.async_update()

    assert collector.last_update_success is False
    client.latest_observations_list.assert_not_awaited()
    requested_id = "14015" if station_id == "auto" else station_id
    assert client.latest_observations.await_args_list == [call(requested_id)] * 3


@pytest.mark.asyncio
async def test_temperature_updates_within_same_whole_degree():
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    payload = await client.latest_observations("14015")
    client.latest_observations = AsyncMock(return_value=payload)

    payload["obs"]["temp"]["dry_bulb_1min_cel"] = 29.8
    first = await collector.async_update()
    assert first["temp"] == 29.8

    payload["obs"]["temp"]["dry_bulb_1min_cel"] = 29.9
    collector._last_update = 0
    second = await collector.async_update()

    assert collector.last_update_success is True
    assert second["temp"] == 29.9
    assert collector.observations_data["data"]["temp"] == 29.9


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("section", "missing_fields"),
    [
        (
            "wind",
            (
                "wind_direction",
                "wind_speed_kilometre",
                "wind_speed_knot",
                "gust_speed_kilometre",
                "gust_speed_knot",
            ),
        ),
        ("precip", ("rain_since_9am",)),
    ],
)
async def test_null_observation_sections_expose_missing_values(section, missing_fields):
    client = FakeApiClient()
    payload = await client.latest_observations("14015")
    payload["obs"][section] = None
    client.latest_observations = AsyncMock(return_value=payload)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert all(
        collector.observations_data["data"][key] is None for key in missing_fields
    )
    if section != "wind":
        assert collector.observations_data["data"]["wind_speed_kilometre"] == 7
    assert collector.observations_data["data"]["temp"] == 23.6
    if section != "precip":
        assert collector.observations_data["data"]["rain_since_9am"] == 1.2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field",
    ["dry_bulb_1min_cel", "apparent_1min_cel", "dry_bulb_max_cel", "dry_bulb_min_cel"],
)
async def test_invalid_observation_temperature_does_not_replace_cache(
    field, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    old_cache = copy.deepcopy(collector._cache["observations_14015"])
    payload = await client.latest_observations("14015")
    payload["obs"]["temp"][field] = "not a number"
    client.latest_observations = AsyncMock(return_value=payload)
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector._cache["observations_14015"] == old_cache
    assert collector.observations_data["data"]["temp"] == 23.6


@pytest.mark.asyncio
@pytest.mark.parametrize("station", [None, {"identity": None}])
async def test_null_station_details_use_place_fallback(station):
    client = FakeApiClient()
    payload = await client.latest_observations("14015")
    payload["stn"] = station
    client.latest_observations = AsyncMock(return_value=payload)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["data"]["station"]["bom_id"] == "14015"
    assert collector.observations_data["data"]["station"]["name"] == "Darwin Airport"


@pytest.mark.asyncio
async def test_invalid_observation_section_preserves_cache_and_reports_failure(
    caplog, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    timestamp = "2026-07-21T11:00:00Z"
    monkeypatch.setattr(NewApiPayloadMapper, "_timestamp", lambda: timestamp)
    client = FakeApiClient()
    payload = await client.latest_observations("14015")
    client.latest_observations = AsyncMock(return_value=payload)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_observations = copy.deepcopy(collector.observations_data)
    payload["obs"]["wind"] = []
    timestamp = "2026-07-21T11:05:00Z"
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.observations_data == cached_observations
    assert "observations_14015 no usable observation was selected" in caplog.text
    assert "obs.wind is not an object or null" in caplog.text


@pytest.mark.asyncio
async def test_forecast_texts_excludes_unrelated_area_codes():
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"].update(
        {
            "region": [{"aac": "NT_FA001"}],
            "public_district": {"aac": "NT_PW001"},
            "coast": {"aac": "NT_MW007"},
            "marine_coast": {"aac": "NT_MW007"},
            "fire_district": {"aac": "NT_FW001"},
            "locality_fcst": {"aac": "NT_PT001"},
            "flood_watch_area": [{"aac": "NT_FL008"}],
            "tidal_location": {"aac": "NT_TP001"},
            "coast_warn": [{"aac": ""}],
            "country": {"aac": "AUS_CO001"},
        }
    )
    client.place_details = AsyncMock(return_value=details)
    client.forecast_texts = AsyncMock(return_value={"fcst": {"daily": []}})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    client.forecast_texts.assert_awaited_once_with(
        [
            "NT_FA001",
            "NT_PW001",
            "NT_MW007",
            "NT_FW001",
            "NT_ME001",
            "NT_PT001",
        ],
        "Australia/Darwin",
    )
    assert collector.last_update_success is True


@pytest.mark.asyncio
async def test_forecast_texts_skipped_without_usable_forecast_codes():
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"] = {
        "nearest": {"id": 14015},
        "locality_fcst": {"aac": ""},
        "precis_fcst": {"aac": ""},
        "flood_watch_area": [{"aac": "NT_FL008"}],
    }
    client.place_details = AsyncMock(return_value=details)
    client.forecast_texts = AsyncMock(return_value={"fcst": {"daily": []}})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    client.forecast_texts.assert_not_awaited()
    assert collector.last_update_success is True


@pytest.mark.asyncio
async def test_failed_forecast_text_refresh_retains_cached_text_without_failing_update(
    monkeypatch, caplog
):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    client.forecast_texts = AsyncMock(side_effect=BoMApiError(422, "forecast_texts"))
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()

    assert collector.last_update_success is True
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Darwin"
    )
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Fine"
    assert collector.daily_forecasts_data["data"][0]["fire_danger"] == "High"
    assert collector.daily_forecasts_data["data"][0]["temp_max"] == 31
    assert "BoM forecast_texts request failed" in caplog.text


@pytest.mark.asyncio
async def test_collector_throttle_returns_current_data_without_changing_status(
    monkeypatch,
):
    collector = NewApiCollector(FakeApiClient(), "p1", -12.46, 130.84)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time.monotonic",
        lambda: 1000,
    )

    first = await collector.async_update()
    collector.last_update_success = False
    second = await collector.async_update()

    assert second == first
    assert collector.last_update_success is False
    assert second["wind_speed_kilometre"] == 7
    assert second["gust_speed_kilometre"] == 14


@pytest.mark.asyncio
async def test_failed_refresh_keeps_cached_payload_and_reports_failure(monkeypatch):
    timestamp = "2026-07-21T11:00:00Z"
    monkeypatch.setattr(NewApiPayloadMapper, "_timestamp", lambda: timestamp)
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_observations = copy.deepcopy(collector.observations_data)

    client.fail_observations = True
    timestamp = "2026-07-21T11:05:00Z"
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.observations_data == cached_observations

    client.fail_observations = False
    timestamp = "2026-07-21T11:10:00Z"
    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.observations_data["metadata"]["response_timestamp"] == timestamp


@pytest.mark.asyncio
async def test_missing_forecast_grid_preserves_payloads_and_marks_refresh_failed():
    collector = NewApiCollector(FakeApiClient(), "p1", -12.46, 130.84)
    await collector.async_update()
    daily = copy.deepcopy(collector.daily_forecasts_data)
    hourly = copy.deepcopy(collector.hourly_forecasts_data)
    assert collector.place_details is not None
    collector.place_details["place"]["gridcells"] = {}
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.daily_forecasts_data == daily
    assert collector.hourly_forecasts_data == hourly


@pytest.mark.asyncio
async def test_missing_wind_is_explicitly_missing_in_coordinator_data():
    client = FakeApiClient()
    observation = await client.latest_observations("14015")
    observation["obs"]["wind"] = {}
    client.latest_observations = AsyncMock(return_value=observation)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    data = await collector.async_update()

    assert data["wind_direction"] is None
    assert data["wind_speed_kilometre"] is None
    assert data["gust_speed_kilometre"] is None


@pytest.mark.parametrize(
    ("method", "invalid_payload"),
    [
        ("daily_forecasts", {}),
        ("daily_forecasts", {"fcst": {"daily": []}}),
        ("daily_forecasts", {"fcst": {"daily": [{"date_utc": "bad"}]}}),
        ("hourly_forecasts", {"fcst": []}),
        ("hourly_forecasts", {"fcst": [{"1hourly": [{"time_utc": "bad"}]}]}),
        ("hourly_forecasts", {"fcst": [{"1hourly": "invalid"}]}),
        (
            "daily_forecasts",
            {
                "fcst": {
                    "daily": [
                        {
                            "date_utc": "2026-07-22",
                            "atm": {"surf_air": {"temp_max_cel": "not a number"}},
                        }
                    ]
                }
            },
        ),
    ],
)
@pytest.mark.asyncio
async def test_invalid_core_forecast_does_not_replace_data_or_cache(
    method, invalid_payload
):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    old_daily = copy.deepcopy(collector.daily_forecasts_data)
    old_hourly = copy.deepcopy(collector.hourly_forecasts_data)
    old_cache = copy.deepcopy(collector._cache[method])
    setattr(client, method, AsyncMock(return_value=invalid_payload))
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.daily_forecasts_data == old_daily
    assert collector.hourly_forecasts_data == old_hourly
    assert collector._cache[method] == old_cache


@pytest.mark.parametrize("invalid", [{}, {"warnings": None}, {"warnings": [{}]}])
@pytest.mark.asyncio
async def test_malformed_warnings_only_disable_warning_sensor_and_recover(invalid):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    old_warnings = copy.deepcopy(collector.warnings_data)
    old_cache = copy.deepcopy(collector._cache["warnings"])
    coordinator = SimpleNamespace(last_update_success=True, data={})
    sensor = WarningsSensor(
        {"collector": collector, "coordinator": coordinator},
        "Home",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    client.warnings = AsyncMock(return_value=invalid)
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.warnings_update_success is False
    assert sensor.available is False
    assert collector.warnings_data == old_warnings
    assert collector._cache["warnings"] == old_cache

    client.warnings = AsyncMock(return_value={"warnings": []})
    collector._last_update = 0
    await collector.async_update()
    assert sensor.available is True
    assert sensor.state == 0
    assert collector.warnings_data["data"] == []


@pytest.mark.asyncio
async def test_warning_transport_failure_retains_existing_global_failure_behavior(
    monkeypatch,
):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    old_warnings = copy.deepcopy(collector.warnings_data)
    client.warnings = AsyncMock(side_effect=BoMApiError(503, "warnings"))
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.warnings_update_success is False
    assert collector.warnings_data == old_warnings


@pytest.mark.asyncio
async def test_warning_duplicate_ids_throttle_invalid_list_and_clear(monkeypatch):
    client = FakeApiClient()
    warnings = [
        {"id": "synthetic-1", "type": "WST"},
        {"id": "synthetic-1", "type": "UNKNOWN", "severity_code": ["CAN"]},
    ]
    client.warnings = AsyncMock(return_value={"warnings": warnings})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    clock = 1000
    observation = await client.latest_observations("14015")
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    client.latest_observations = AsyncMock(return_value=observation)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time",
        SimpleNamespace(monotonic=lambda: clock, time=lambda: clock),
    )

    state = await collector.async_update()
    assert state["warnings"] == 2
    assert collector.warnings_update_success is True
    assert collector.last_update_success is True
    assert collector.warnings_data["data"] == [
        {
            **warnings[0],
            "type": "severe_thunderstorm_warning",
            "type_code": "WST",
            "short_title": "Severe Thunderstorm Warning",
            "icon": "mdi:weather-lightning",
        },
        {
            **warnings[1],
            "phase": "cancelled",
            "icon": "mdi:alert",
            "type_code": "UNKNOWN",
        },
    ]
    client.warnings.assert_awaited_once_with(130.84, -12.46)
    previous = copy.deepcopy(collector.warnings_data)
    cached = copy.deepcopy(collector._cache["warnings"])

    client.warnings.return_value = {"warnings": [{"id": " "}]}
    clock += 299
    assert (await collector.async_update())["warnings"] == 2
    assert client.warnings.await_count == 1
    assert collector.warnings_update_success is True
    assert collector.warnings_data == previous

    clock += 1
    assert (await collector.async_update())["warnings"] == 2
    assert client.warnings.await_count == 2
    assert collector.warnings_update_success is False
    assert collector.last_update_success is True
    assert collector.warnings_data == previous
    assert collector._cache["warnings"] == cached

    client.warnings.return_value = {"warnings": []}
    clock += 299
    assert (await collector.async_update())["warnings"] == 2
    assert collector.warnings_update_success is False
    assert client.warnings.await_count == 2

    clock += 1
    assert (await collector.async_update())["warnings"] == 0
    assert client.warnings.await_count == 3
    assert collector.warnings_update_success is True
    assert collector.last_update_success is True
    assert collector.warnings_data["data"] == []


@pytest.mark.asyncio
async def test_observed_warning_types_preserve_list_membership():
    client = FakeApiClient()
    warnings = [
        {"id": "synthetic-1", "type": "WFL", "issue_type": "Update"},
        {"id": "synthetic-2", "type": "WHW", "severity_code": ["CAN", "SEV"]},
        {"id": "synthetic-3", "type": "WMS", "severity_code": ["STR", "CAN"]},
        {"id": "synthetic-4", "type": "WOW", "area_state_code": None},
        {"id": "synthetic-5", "type": "WFW"},
        {"id": "synthetic-6", "type": "WSG", "issue_type": "Cancel"},
        {"id": "synthetic-7", "type": "WST"},
        {"id": "synthetic-8", "type": "UNKNOWN"},
    ]
    client.warnings = AsyncMock(return_value={"warnings": warnings})
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    state = await collector.async_update()

    assert state["warnings"] == len(warnings)
    assert collector.warnings_update_success is True
    assert collector.last_update_success is True
    assert collector.warnings_data["data"] == [
        {
            **warnings[0],
            "type": "flood_warning",
            "type_code": "WFL",
            "short_title": "Flood Warning",
            "icon": "mdi:home-flood",
            "phase": "update",
        },
        {
            **warnings[1],
            "type": "heatwave_warning",
            "type_code": "WHW",
            "short_title": "Heatwave Warning",
            "icon": "mdi:thermometer-high",
        },
        {
            **warnings[2],
            "type": "marine_wind_warning",
            "type_code": "WMS",
            "short_title": "Marine Wind Warning",
            "icon": "mdi:weather-windy",
        },
        {
            "id": "synthetic-4",
            "type": "ocean_wind_warning",
            "type_code": "WOW",
            "short_title": "Ocean Wind Warning",
            "icon": "mdi:weather-windy",
        },
        {
            **warnings[4],
            "type": "fire_weather_warning",
            "type_code": "WFW",
            "short_title": "Fire Weather Warning",
            "icon": "mdi:fire-alert",
        },
        {
            **warnings[5],
            "type": "sheep_graziers_warning",
            "type_code": "WSG",
            "short_title": "Sheep Graziers Warning",
            "icon": "mdi:sheep",
            "phase": "cancelled",
        },
        {
            **warnings[6],
            "type": "severe_thunderstorm_warning",
            "type_code": "WST",
            "short_title": "Severe Thunderstorm Warning",
            "icon": "mdi:weather-lightning",
        },
        {**warnings[7], "type_code": "UNKNOWN", "icon": "mdi:alert"},
    ]
    client.warnings.assert_awaited_once_with(130.84, -12.46)


@pytest.mark.asyncio
async def test_null_optional_weather_fields_do_not_invalidate_core_forecasts():
    client = FakeApiClient()
    daily = await client.daily_forecasts(316, 651, "Australia/Darwin")
    hourly = await client.hourly_forecasts(316, 651, "Australia/Darwin")
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["weather"] = None
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["precip"] = None
    hourly["fcst"][0]["1hourly"][0]["atm"]["surf_air"]["wind"] = None
    client.daily_forecasts = AsyncMock(return_value=daily)
    client.hourly_forecasts = AsyncMock(return_value=hourly)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["icon_descriptor"] is None
    assert collector.daily_forecasts_data["data"][0]["rain_amount_range"] is None
    assert collector.hourly_forecasts_data["data"][0]["wind_speed_kilometre"] is None


@pytest.mark.asyncio
async def test_malformed_optional_response_does_not_replace_cache_or_break_core():
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    old_cache = copy.deepcopy(collector._cache["three_hourly_forecasts"])
    client.three_hourly_forecasts = AsyncMock(return_value={"fcst": "bad"})
    collector._last_update = 0

    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.hourly_forecasts_data["data"][0]["icon_descriptor"] == "rain"
    assert collector._cache["three_hourly_forecasts"] == old_cache


@pytest.mark.parametrize(
    "method", ["astronomical_forecasts", "three_hourly_forecasts", "forecast_texts"]
)
@pytest.mark.parametrize("previous_success", [False, True])
@pytest.mark.asyncio
async def test_optional_failure_retains_cache_or_clears_affected_values_and_recovers(
    method, previous_success, monkeypatch
):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    if previous_success:
        await collector.async_update()
    original = getattr(client, method)
    setattr(client, method, AsyncMock(side_effect=BoMApiError(503, method)))
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    data = await collector.async_update()

    assert collector.last_update_success is True
    assert data["temp"] == 23.6
    daily = collector.daily_forecasts_data["data"][0]
    hourly = collector.hourly_forecasts_data["data"][0]
    assert daily["temp_max"] == 31
    if method == "forecast_texts" and not previous_success:
        assert daily["extended_text"] is None
        assert daily["fire_danger"] is None
    else:
        assert daily["extended_text"] == "Sunny in Darwin"
        assert daily["fire_danger"] == "High"
    if method == "astronomical_forecasts" and not previous_success:
        assert daily["astronomical_sunrise_time"] is None
        assert hourly["is_night"] is None
    else:
        assert daily["astronomical_sunrise_time"] is not None
        assert hourly["is_night"] is not None
    if method == "three_hourly_forecasts" and not previous_success:
        assert hourly["icon_descriptor"] is None
        assert hourly["rain_amount_range"] is None
    else:
        assert hourly["icon_descriptor"] == "rain"
        assert hourly["rain_amount_range"] is not None

    setattr(client, method, original)
    collector._last_update = 0
    await collector.async_update()
    assert collector.last_update_success is True
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Darwin"
    )
    assert collector.hourly_forecasts_data["data"][0]["icon_descriptor"] == "rain"


@pytest.mark.asyncio
async def test_failed_or_malformed_forecast_texts_retains_cached_short_text(
    monkeypatch,
):
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"] = {
        "nearest": {"id": "14015", "name": "Darwin Airport"},
        "public_district": {"aac": "WA_PW001"},
        "precis_fcst": {"aac": "WA_PT001"},
    }
    client.place_details = AsyncMock(return_value=details)
    mode = "initial"

    async def forecast_texts(aac, timezone):
        assert aac == ["WA_PW001", "WA_PT001"]
        if mode == "error":
            raise BoMApiError(503, "forecast_texts")
        if mode == "malformed":
            return {"fcst": "malformed"}
        precis_text = "Sunny." if mode == "initial" else "Mostly sunny."
        return {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {"weather": {"locality_text": "Sunny in Perth"}}
                        },
                    },
                    {
                        "date_utc": "2026-07-22",
                        "atm": {"surf_air": {"weather": {"precis_text": precis_text}}},
                    },
                ]
            }
        }

    client.forecast_texts = AsyncMock(side_effect=forecast_texts)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()
    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Perth"
    )

    # Transient API error on forecast_texts retains cached short_text and extended_text.
    mode = "error"
    collector._last_update = 0
    await collector.async_update()
    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Perth"
    )

    # Malformed forecast_texts response also retains cached short_text.
    mode = "malformed"
    collector._last_update = 0
    await collector.async_update()
    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."

    # Subsequent valid poll updates short_text.
    mode = "recovered"
    collector._last_update = 0
    await collector.async_update()
    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Mostly sunny."


def _enrichment_warning(issue="2026-01-01T00:00:00Z"):
    return {
        "id": "IDQ00000",
        "type": "WFL",
        "issue_datetime_utc": issue,
        "severity_code": ["MIN"],
    }


def _enrichment_details(warning, text="Synthetic flood information"):
    return {
        "ref": {"product": {"number": warning["id"]}},
        "meta": {"issue_datetime_utc": warning["issue_datetime_utc"]},
        "warning": {"id": warning["id"], "info": [{"summary": text}]},
    }


@pytest.mark.parametrize("enabled", [False, True])
def test_warning_image_cache_constructor(enabled):
    client = FakeApiClient()
    cache = object()
    collector = NewApiCollector(
        client,
        "p1",
        -12.46,
        130.84,
        warning_enrichment_enabled=enabled,
        warning_image_cache=cache,
    )
    if enabled:
        assert collector._warning_enrichment._image_cache is cache
    else:
        assert collector._warning_enrichment is None


@pytest.mark.asyncio
async def test_warning_enrichment_disabled_by_default():
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(return_value=_enrichment_details(warning))
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    assert (await collector.async_update())["warnings"] == 1
    client.warning_details.assert_not_awaited()
    assert "summary" not in collector.warnings_data["data"][0]
    assert "enrichment_status" not in collector.warnings_data["data"][0]
    assert collector.warnings_update_success is True
    assert collector.last_update_success is True


@pytest.mark.asyncio
async def test_enabled_enrichment_refresh_cache_failure_and_recovery(monkeypatch):
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(return_value=_enrichment_details(warning))
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=True
    )

    state = await collector.async_update()
    assert state["warnings"] == 1
    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    assert collector.warnings_data["data"][0] == {
        **warning,
        "type": "flood_warning",
        "type_code": "WFL",
        "short_title": "Flood Warning",
        "icon": "mdi:home-flood",
        "issue_time": warning["issue_datetime_utc"],
        "summary": "Synthetic flood information",
        "enrichment_status": "complete",
    }
    assert collector._cache["warnings"]["data"] == {"warnings": [warning]}
    client.warning_details.assert_awaited_once_with(warning["id"])

    # Throttled and unchanged refreshes do not trigger another details call.
    assert await collector.async_update() == state
    client.warnings.assert_awaited_once_with(130.84, -12.46)
    collector._last_update = 0
    assert (await collector.async_update())["warnings"] == 1
    client.warning_details.assert_awaited_once_with(warning["id"])
    previous = copy.deepcopy(collector.warnings_data)

    # A malformed snapshot must not replace the enriched list or clear its cache.
    collector._last_update = 0
    client.warnings.return_value = {"warnings": None}
    assert (await collector.async_update())["warnings"] == 1
    assert collector.warnings_data == previous
    assert collector.last_update_success is True
    assert collector.warnings_update_success is False
    client.warning_details.assert_awaited_once_with(warning["id"])

    # Transport failures retain the existing global availability behaviour.
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    collector._last_update = 0
    client.warnings.side_effect = BoMApiError(503, "warnings")
    assert (await collector.async_update())["warnings"] == 1
    assert collector.warnings_data == previous
    assert collector.last_update_success is False
    assert collector.warnings_update_success is False
    client.warning_details.assert_awaited_once_with(warning["id"])

    # Recover with the same revision; it should still be cached.
    collector._last_update = 0
    client.warnings.side_effect = None
    client.warnings.return_value = {"warnings": [warning]}
    await collector.async_update()
    assert collector.warnings_data["data"] == previous["data"]
    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    client.warning_details.assert_awaited_once_with(warning["id"])

    # A fresh revision must not inherit old text when details retrieval fails.
    updated = _enrichment_warning("2026-01-01T01:00:00Z")
    collector._last_update = 0
    client.warnings.return_value = {"warnings": [updated]}
    client.warning_details.side_effect = TimeoutError
    assert (await collector.async_update())["warnings"] == 1
    assert "summary" not in collector.warnings_data["data"][0]
    assert collector.warnings_data["data"][0]["enrichment_status"] == "unavailable"
    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    assert client.warning_details.await_count == 2

    # A fresh authoritative clear prunes state; the returning revision can fetch.
    collector._last_update = 0
    client.warnings.return_value = {"warnings": []}
    assert (await collector.async_update())["warnings"] == 0
    assert collector.warnings_update_success is True
    assert collector.warnings_data["data"] == []
    collector._last_update = 0
    client.warnings.return_value = {"warnings": [updated]}
    client.warning_details.side_effect = None
    client.warning_details.return_value = _enrichment_details(updated, "Updated text")
    assert (await collector.async_update())["warnings"] == 1
    assert collector.warnings_data["data"][0]["summary"] == "Updated text"
    assert client.warning_details.await_count == 3


@pytest.mark.asyncio
async def test_warning_enrichment_preserves_base_when_orchestration_raises(monkeypatch):
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=True
    )
    enrich = AsyncMock(side_effect=RuntimeError("optional failure"))
    monkeypatch.setattr(collector._warning_enrichment, "enrich", enrich)

    assert (await collector.async_update())["warnings"] == 1
    assert collector.warnings_data["data"][0]["id"] == warning["id"]
    assert "summary" not in collector.warnings_data["data"][0]
    assert collector.warnings_data["data"][0]["enrichment_status"] == "unavailable"
    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    enrich.assert_awaited_once()


@pytest.mark.asyncio
async def test_warning_enrichment_caches_are_isolated_between_collectors():
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(return_value=_enrichment_details(warning))
    first, second = (
        NewApiCollector(
            client, "p1", -12.46, longitude, warning_enrichment_enabled=True
        )
        for longitude in (130.84, 130.85)
    )

    await first.async_update()
    await second.async_update()
    assert client.warning_details.await_count == 2
    first.warnings_data["data"][0]["summary"] = "Changed by consumer"
    assert second.warnings_data["data"][0]["summary"] == "Synthetic flood information"
    first._last_update = 0
    await first.async_update()
    assert first.warnings_data["data"][0]["summary"] == "Synthetic flood information"
    assert client.warning_details.await_count == 2


@pytest.mark.asyncio
async def test_enabled_collector_uses_real_details_transport_and_parser():
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})

    async def chunks(_size):
        payload = _enrichment_details(warning, "<p>Flood &amp; rain</p>")
        yield json.dumps(payload).encode()

    response = SimpleNamespace(
        status=200,
        headers={},
        content_type="application/json",
        content_length=None,
        content=SimpleNamespace(iter_chunked=chunks),
    )
    request = MagicMock()
    request.__aenter__.return_value = response
    session = MagicMock()
    session.get.return_value = request
    client._session = session
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=True
    )

    assert (await collector.async_update())["warnings"] == 1
    assert collector.warnings_data["data"][0]["summary"] == "Flood & rain"
    assert collector.last_update_success is True
    assert collector.warnings_update_success is True
    assert session.get.call_count == 1
    assert session.get.call_args.args[0].endswith("/warnings/warning/IDQ00000")
    assert session.get.call_args.kwargs["auto_decompress"] is False
    request.__aexit__.assert_awaited_once()


@pytest.mark.asyncio
async def test_warning_enrichment_duplicate_snapshot_does_not_prune_cache():
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(return_value=_enrichment_details(warning))
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=True
    )
    await collector.async_update()
    collector._last_update = 0
    client.warnings.return_value = {"warnings": [warning, warning]}
    assert (await collector.async_update())["warnings"] == 2
    assert collector.warnings_update_success is True
    assert all("summary" not in item for item in collector.warnings_data["data"])
    client.warning_details.assert_awaited_once()

    collector._last_update = 0
    client.warnings.return_value = {"warnings": [warning]}
    await collector.async_update()
    summary = collector.warnings_data["data"][0]["summary"]
    assert summary == "Synthetic flood information"
    client.warning_details.assert_awaited_once()


@pytest.mark.asyncio
async def test_warning_enrichment_cancellation_propagates_from_collector():
    client = FakeApiClient()
    warning = _enrichment_warning()
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(side_effect=asyncio.CancelledError)
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=True
    )

    with pytest.raises(asyncio.CancelledError):
        await collector.async_update()
    client.warning_details.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_collector_publishes_extended_warning_fields_from_one_details_call(
    enabled,
):
    client = FakeApiClient()
    warning = _enrichment_warning()
    details = _enrichment_details(warning)
    details["ref"]["type"] = "WFL"
    details["warning"].update(
        {
            "advice": "<p>Safety Advice:</p><ul><li>Do not enter floodwater.</li></ul>",
            "next_issue": "Tomorrow afternoon",
            "validity_text": "Valid until tomorrow",
            "instruction": "Visit https://example.invalid/flood.",
        }
    )
    details["warning"]["info"].append(
        {
            "type": "WFL",
            "for_text": "Example River",
            "flood_status": "Moderate flooding",
            "area": [{"geocode": [{"type": "aac:river_obs_site", "name": "Gauge"}]}],
            "river_site_obs": [{"height_m": "4.85"}],
        }
    )
    client.warnings = AsyncMock(return_value={"warnings": [warning]})
    client.warning_details = AsyncMock(return_value=details)
    collector = NewApiCollector(
        client, "p1", -12.46, 130.84, warning_enrichment_enabled=enabled
    )

    assert (await collector.async_update())["warnings"] == 1
    result = collector.warnings_data["data"][0]
    assert result["short_title"] == "Flood Warning"
    assert result["icon"] == "mdi:home-flood"
    assert collector.warnings_update_success is True
    assert collector.last_update_success is True
    if not enabled:
        for field in (
            "summary",
            "details",
            "safety_advice",
            "next_issue",
            "validity_period",
            "reference_links",
            "river_heights",
            "enrichment_status",
        ):
            assert field not in result
        client.warning_details.assert_not_awaited()
        return
    assert result["details"] == "Example River\nModerate flooding"
    assert result["safety_advice"] == (
        "• Do not enter floodwater.\nVisit https://example.invalid/flood."
    )
    assert result["next_issue"] == "Tomorrow afternoon"
    assert result["validity_period"] == "Valid until tomorrow"
    assert result["reference_links"] == ["https://example.invalid/flood"]
    assert result["river_heights"] == [
        {"location": "Gauge", "height": 4.85, "unit": "m"}
    ]
    assert result["enrichment_status"] == "complete"
    client.warning_details.assert_awaited_once_with(warning["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403])
async def test_fetch_does_not_retry_permanent_4xx(status, monkeypatch):
    client = FakeApiClient()
    sleep = AsyncMock()
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        sleep,
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    request = AsyncMock(side_effect=BoMApiError(status, "forecast"))

    data, ok, invalid = await collector._fetch("daily_forecasts", request)

    assert (data, ok, invalid) == (None, False, False)
    assert request.await_count == 1
    sleep.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        BoMApiError(429, "forecast"),
        BoMApiError(503, "forecast"),
        aiohttp.ClientConnectionError("offline"),
    ],
)
async def test_fetch_retries_transient_and_rate_limit_errors_with_backoff(
    error, monkeypatch
):
    client = FakeApiClient()
    sleep = AsyncMock()
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        sleep,
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    request = AsyncMock(side_effect=error)

    data, ok, invalid = await collector._fetch("daily_forecasts", request)

    assert (data, ok, invalid) == (None, False, False)
    assert request.await_count == MAX_RETRIES
    assert sleep.await_args_list == [call(1), call(2)]


@pytest.mark.asyncio
async def test_rejected_primary_and_failing_fallback_are_independently_bounded(
    monkeypatch,
):
    client = FakeApiClient()
    details = await client.place_details("p1")
    details["place"]["location_hierarchy"]["nearby"] = [
        {"id": "14016", "name": "Nearby", "distance": 120}
    ]
    client.place_details = AsyncMock(return_value=details)
    stale = await client.latest_observations("14015")
    stale["obs"]["datetime_utc"] = (
        datetime.now(UTC) - timedelta(minutes=31)
    ).isoformat()
    client.latest_observations = AsyncMock(return_value=stale)
    client.latest_observations_list = AsyncMock(
        side_effect=BoMApiError(503, "batch observations")
    )
    sleep = AsyncMock()
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        sleep,
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()

    assert collector.last_update_success is False
    assert client.latest_observations.await_count == MAX_RETRIES
    assert client.latest_observations_list.await_count == MAX_RETRIES
    assert sleep.await_args_list == [call(1), call(2), call(1), call(2)]


@pytest.mark.asyncio
async def test_retry_cancellation_propagates_without_extra_attempts(monkeypatch):
    client = FakeApiClient()
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        sleep,
    )
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    request = AsyncMock(side_effect=BoMApiError(503, "forecast"))

    with pytest.raises(asyncio.CancelledError):
        await collector._fetch("daily_forecasts", request)

    assert request.await_count == 1
    sleep.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_empty_optional_responses_do_not_overwrite_cached_values():
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()

    client.forecast_texts = AsyncMock(return_value={"fcst": {"daily": []}})
    client.three_hourly_forecasts = AsyncMock(return_value={"fcst": [{"3hourly": []}]})
    collector._last_update = 0
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Fine"
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Darwin"
    )
    assert collector.hourly_forecasts_data["data"][0]["icon_descriptor"] == "rain"


@pytest.mark.asyncio
async def test_partial_forecast_texts_response_preserves_cached_precis_and_locality():
    client = FakeApiClient()
    mode = "initial"

    async def forecast_texts(aac, timezone):
        if mode == "initial":
            return {
                "fcst": {
                    "daily": [
                        {
                            "date_utc": "2026-07-22",
                            "atm": {
                                "surf_air": {
                                    "weather": {
                                        "locality_text": "Sunny in Perth",
                                        "precis_text": "Sunny.",
                                    }
                                }
                            },
                        }
                    ]
                }
            }
        if mode == "partial":
            return {
                "fcst": {
                    "daily": [
                        {
                            "date_utc": "2026-07-22",
                            "atm": {
                                "surf_air": {
                                    "weather": {
                                        "public_district_text": "District fallback"
                                    }
                                }
                            },
                        }
                    ]
                }
            }
        return {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {
                                "weather": {
                                    "locality_text": "Cloudy in Perth",
                                    "precis_text": "Mostly sunny.",
                                }
                            }
                        },
                    }
                ]
            }
        }

    client.forecast_texts = AsyncMock(side_effect=forecast_texts)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Perth"
    )

    mode = "partial"
    collector._last_update = 0
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Perth"
    )

    mode = "updated"
    collector._last_update = 0
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Mostly sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Cloudy in Perth"
    )


@pytest.mark.asyncio
async def test_partial_forecast_texts_expires_omitted_field_and_clears_fire_danger(
    monkeypatch,
):
    client = FakeApiClient()
    clock = 1000.0
    observation = await client.latest_observations("14015")
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    client.latest_observations = AsyncMock(return_value=observation)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time",
        SimpleNamespace(monotonic=lambda: clock, time=lambda: clock),
    )

    mode = "initial"

    async def forecast_texts(aac, timezone):
        if mode == "initial":
            return {
                "fcst": {
                    "daily": [
                        {
                            "date_utc": "2026-07-22",
                            "atm": {
                                "surf_air": {
                                    "weather": {
                                        "locality_text": "Sunny in Perth",
                                        "precis_text": "Sunny.",
                                    }
                                }
                            },
                            "terr": {"surf_land": {"fire_danger": {"rating": "High"}}},
                        }
                    ]
                }
            }
        return {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {
                                "weather": {"public_district_text": "District fallback"}
                            }
                        },
                    }
                ]
            }
        }

    client.forecast_texts = AsyncMock(side_effect=forecast_texts)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert collector.daily_forecasts_data["data"][0]["fire_danger"] == "High"

    # Partial 200 within TTL keeps omitted precis_text/locality_text, but clears fire_danger.
    mode = "partial"
    clock = 1300.0
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Sunny."
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"] == "Sunny in Perth"
    )
    assert collector.daily_forecasts_data["data"][0]["fire_danger"] is None

    # Repeated partial 200s must NOT extend the original TTL indefinitely.
    clock = 1000.0 + MAX_OPTIONAL_CACHE_AGE + 1
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] is None
    assert (
        collector.daily_forecasts_data["data"][0]["extended_text"]
        == "District fallback"
    )


@pytest.mark.asyncio
async def test_stale_optional_cache_expires_after_ttl(monkeypatch):

    client = FakeApiClient()
    clock = 1000.0
    observation = await client.latest_observations("14015")
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    client.latest_observations = AsyncMock(return_value=observation)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time",
        SimpleNamespace(monotonic=lambda: clock, time=lambda: clock),
    )
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Fine"

    client.forecast_texts = AsyncMock(side_effect=BoMApiError(503, "forecast_texts"))
    clock += MAX_OPTIONAL_CACHE_AGE + 1
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    await collector.async_update()

    assert collector.last_update_success is True
    assert collector.daily_forecasts_data["data"][0]["short_text"] is None
    assert collector.daily_forecasts_data["data"][0]["extended_text"] is None


@pytest.mark.asyncio
async def test_partial_required_forecast_failure_preserves_cache_timestamp(monkeypatch):
    client = FakeApiClient()
    clock = 1000.0
    observation = await client.latest_observations("14015")
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    client.latest_observations = AsyncMock(return_value=observation)
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.time",
        SimpleNamespace(monotonic=lambda: clock, time=lambda: clock),
    )
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    assert collector._cache["daily_forecasts"]["timestamp"] == 1000.0

    client.hourly_forecasts = AsyncMock(side_effect=BoMApiError(503, "hourly"))
    clock = 1500.0
    observation["obs"]["datetime_utc"] = datetime.fromtimestamp(clock, UTC).isoformat()
    await collector.async_update()

    assert collector.last_update_success is False
    assert collector._cache["daily_forecasts"]["timestamp"] == 1000.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "details",
    [
        {},
        {"place": None},
        {"place": []},
        {"place": {"coordinate": []}},
        {"place": {"location_hierarchy": ["nearest"]}},
        {"place": {"location_hierarchy": {"nearest": ["x"]}}},
        {"place": {"gridcells": ["x"]}},
        {"place": {"gridcells": {"forecast": ["x"]}}},
    ],
)
async def test_malformed_place_details_fail_the_update_without_raising(details):
    client = FakeApiClient()
    client.place_details = AsyncMock(return_value=details)
    collector = NewApiCollector(client, "p1", -12.46, 130.84)

    state = await collector.async_update()

    assert collector.last_update_success is False
    assert collector.locations_data is None
    assert state["warnings"] == 0
    assert state.get("temp") is None
