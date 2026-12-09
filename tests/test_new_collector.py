"""Tests for the active collector backed by BoM's newer API."""

import copy
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import aiohttp
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    PLACE_AUTOCOMPLETE_FILTER,
    BoMApiError,
    NewApiClient,
)
from custom_components.bureau_of_meteorology.PyBoM.new_collector import (
    NewApiCollector,
)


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
                "datetime_utc": "2026-07-21T11:00:00Z",
                "temp": {
                    "dry_bulb_1min_cel": 23.6,
                    "apparent_1min_cel": 25.2,
                    "rel_hum_percent": 80,
                    "dry_bulb_max_cel": 30,
                    "dry_bulb_min_cel": 21,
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
    assert collector.observations_data["data"]["temp"] == 24
    assert collector.observations_data["data"]["wind_speed_kilometre"] == 7
    assert collector.daily_forecasts_data["data"][0]["extended_text"] == (
        "Sunny in Darwin"
    )
    assert collector.daily_forecasts_data["data"][0]["short_text"] == "Fine"
    assert collector.daily_forecasts_data["data"][0]["fire_danger"] == "High"
    assert collector.hourly_forecasts_data["data"][0]["icon_descriptor"] == "rain"
    assert collector.warnings_data["data"] == [{"id": "warning-1"}]
    assert state["temp"] == 24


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
async def test_failed_forecast_text_refresh_marks_update_failed(monkeypatch):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_daily = copy.deepcopy(collector.daily_forecasts_data)
    client.forecast_texts = AsyncMock(side_effect=BoMApiError(422, "forecast_texts"))
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )

    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.daily_forecasts_data == cached_daily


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


@pytest.mark.asyncio
async def test_failed_refresh_keeps_cached_payload_and_reports_failure(monkeypatch):
    client = FakeApiClient()
    collector = NewApiCollector(client, "p1", -12.46, 130.84)
    await collector.async_update()
    cached_observations = copy.deepcopy(collector.observations_data)

    client.fail_observations = True
    collector._last_update = 0
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.new_collector.asyncio.sleep",
        AsyncMock(),
    )
    await collector.async_update()

    assert collector.last_update_success is False
    assert collector.observations_data == cached_observations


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
