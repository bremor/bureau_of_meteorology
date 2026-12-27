"""Tests for the isolated newer BoM API client and payload adapters."""

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.conditions import resolve_condition
from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    API_BASE,
    PICKER_STATION_FILTER,
    PLACE_AUTOCOMPLETE_FILTER,
    BoMApiError,
    NewApiClient,
    NewApiPayloadMapper,
)


class Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return deepcopy(self.payload)


class Session:
    def __init__(self, response=None):
        self.response = response or Response({"result": "ok"})
        self.calls = []

    def get(self, url, *, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return self.response


@pytest.mark.parametrize(
    ("method", "args", "kwargs", "path", "params", "headers"),
    [
        (
            "autocomplete_places",
            ("Darwin City NT",),
            {},
            "/locations/places/autocomplete",
            {
                "name": "Darwin City NT",
                "limit": "5",
                "website-sort": "true",
                "include-states": "true",
                "include-districts": "true",
            },
            {
                "Origin": "https://www.bom.gov.au",
                "Referer": "https://www.bom.gov.au/",
            },
        ),
        (
            "search_coordinates",
            (-12.460834, 130.844442),
            {},
            "/locations/places/search",
            {
                "coordinate": '"130.844,-12.461"',
                "filter": "type:place,nearby_type:bom_stn",
                "radius": "100000",
                "website-sort": "true",
            },
            None,
        ),
        (
            "place_details",
            ("o6051889726",),
            {},
            "/locations/places/details/place/o6051889726",
            {
                "filter": PLACE_AUTOCOMPLETE_FILTER,
                "radius": "100000",
                "nearby_limit": "10",
            },
            None,
        ),
        (
            "place_details",
            ("o6051889726",),
            {"filter": PICKER_STATION_FILTER},
            "/locations/places/details/place/o6051889726",
            {
                "filter": "nearby_type:bom_stn,capability:SENSOR_TEMPERATURE_DB",
                "radius": "100000",
                "nearby_limit": "10",
            },
            None,
        ),
        (
            "daily_forecasts",
            (316, 651, "Australia/Darwin"),
            {},
            "/forecasts/daily/316/651",
            {"timezone": "Australia/Darwin"},
            None,
        ),
        (
            "hourly_forecasts",
            (316, 651, "Australia/Darwin"),
            {},
            "/forecasts/1hourly/316/651",
            {"timezone": "Australia/Darwin"},
            None,
        ),
        (
            "three_hourly_forecasts",
            (316, 651, "Australia/Darwin"),
            {},
            "/forecasts/3hourly/316/651",
            {"timezone": "Australia/Darwin"},
            None,
        ),
        (
            "astronomical_forecasts",
            (130.844442, -12.460834),
            {},
            "/forecasts/astro/130.844442/-12.460834",
            None,
            None,
        ),
        (
            "forecast_texts",
            ("NT_ME001", "Australia/Darwin"),
            {},
            "/forecasts/texts",
            {"aac": "NT_ME001", "timezone": "Australia/Darwin"},
            None,
        ),
        (
            "latest_observations",
            (14015,),
            {},
            "/observations/latest/14015/atm/surf_air",
            {"include_qc_results": "false"},
            None,
        ),
        (
            "warnings",
            (130.844442, -12.460834),
            {},
            "/warnings/list",
            {"area_type": "coordinate", "area_code": "130.84,-12.46"},
            None,
        ),
    ],
)
@pytest.mark.asyncio
async def test_new_api_client_requests_each_endpoint(
    method, args, kwargs, path, params, headers
):
    session = Session()
    client = NewApiClient(session)

    result = await getattr(client, method)(*args, **kwargs)

    assert result == {"result": "ok"}
    assert session.calls == [
        {
            "url": API_BASE + path,
            "params": params,
            "headers": {
                "User-Agent": "MakeThisAPIOpenSource/1.0.0",
                **(headers or {}),
            },
        }
    ]


@pytest.mark.asyncio
async def test_new_api_client_raises_on_http_error():
    session = Session(Response({"error": "not found"}, status=404))
    client = NewApiClient(session)

    with pytest.raises(BoMApiError) as error:
        await client.place_details("missing")

    assert error.value.status == 404
    assert error.value.url.endswith("/locations/places/details/place/missing")


@pytest.mark.parametrize(
    ("method", "args", "path", "params", "payload"),
    [
        (
            "tidal_forecasts",
            ("SA_TP017",),
            "/forecasts/tidal/SA_TP017",
            None,
            {"fcst": {"daily": [{"tide": [{"height_m": 2.33, "type": "high"}]}]}},
        ),
        (
            "recent_observations",
            ("23000", "2026-12-05T21:30:00Z", "2026-12-08T21:30:00Z", "PT30M"),
            "/observations/recent/23000/atm/surf_air",
            {
                "from_time_utc": "2026-12-05T21:30:00Z",
                "to_time_utc": "2026-12-08T21:30:00Z",
                "duration": "PT30M",
                "include_qc_results": "false",
            },
            {"obs_recent": [{"date": "2026-12-06", "obs": [{"temp": 23.2}]}]},
        ),
        (
            "observation_extremes",
            ("23000",),
            "/observations/extremes/latest/atm/surf_air",
            {"bom_stn_num": "23000"},
            {"obs": {"temp": {"dry_bulb_max_cel": 16.3}}},
        ),
        (
            "latest_observations_list",
            (["23000", "23154"],),
            "/observations/latest-list/atm/surf_air",
            [
                ("bom_stn_num", "23000"),
                ("bom_stn_num", "23154"),
                ("include_qc_results", "false"),
            ],
            {"obs_list": [{"stn": {"identity": {"bom_stn_num": 23000}}}]},
        ),
    ],
    ids=["tides", "recent", "extremes", "station-list"],
)
@pytest.mark.asyncio
async def test_additional_weather_endpoints_return_raw_responses(
    method, args, path, params, payload
):
    session = Session(Response(payload))

    result = await getattr(NewApiClient(session), method)(*args)

    assert result == payload
    assert session.calls == [
        {
            "url": API_BASE + path,
            "params": params,
            "headers": {"User-Agent": "MakeThisAPIOpenSource/1.0.0"},
        }
    ]


@pytest.mark.asyncio
async def test_forecast_texts_supports_multiple_areas_without_mapping_response():
    payload = {
        "fcst": {
            "daily": [
                {
                    "terr": {"surf_land": {"fire_danger": {"rating": "Extreme"}}},
                    "ocn": {"surf_water": {"sea_height_summary": "Below 0.5 metres"}},
                }
            ]
        }
    }
    session = Session(Response(payload))

    result = await NewApiClient(session).forecast_texts(
        ["NSW_PW005", "NSW_FW004", "NSW_MW009"], "Australia/Sydney"
    )

    assert result == payload
    assert session.calls[0]["params"] == [
        ("aac", "NSW_PW005"),
        ("aac", "NSW_FW004"),
        ("aac", "NSW_MW009"),
        ("timezone", "Australia/Sydney"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("longitude", "latitude", "expected"),
    [
        (151.2048, -33.8593, "151.20,-33.85"),
        (-33.8593, 151.2099, "-33.85,151.20"),
        (1.15, -1.15, "1.15,-1.15"),
        (0.009, -0.009, "0.00,-0.00"),
    ],
    ids=["sydney", "opposite-signs", "exact-boundary", "near-zero"],
)
async def test_warning_coordinates_truncate_toward_zero(longitude, latitude, expected):
    session = Session()

    await NewApiClient(session).warnings(longitude, latitude)

    assert session.calls[0]["params"] == {
        "area_type": "coordinate",
        "area_code": expected,
    }


@pytest.mark.asyncio
async def test_additional_weather_endpoint_propagates_http_errors():
    session = Session(Response({"error": "unavailable"}, status=503))

    with pytest.raises(BoMApiError) as error:
        await NewApiClient(session).tidal_forecasts("SA_TP017")

    assert error.value.status == 503
    assert error.value.url == API_BASE + "/forecasts/tidal/SA_TP017"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("forecast_texts", ([], "Australia/Sydney")),
        ("latest_observations_list", ([],)),
        ("latest_observations_list", ("23000",)),
    ],
    ids=["no-area-codes", "no-station-ids", "station-string-not-list"],
)
async def test_batch_endpoints_reject_missing_or_invalid_lists(method, args):
    session = Session()

    with pytest.raises(ValueError):
        await getattr(NewApiClient(session), method)(*args)

    assert session.calls == []


def test_place_mapper_builds_legacy_location_data():
    result = NewApiPayloadMapper.place_to_location(
        {
            "place": {
                "id": "p1",
                "name": "Darwin",
                "state": {"abbrev": "NT"},
                "timezone": "Australia/Darwin",
                "coordinate": {"latitude": -12.46, "longitude": 130.84},
            }
        }
    )

    assert result["data"] == {
        "id": "p1",
        "name": "Darwin",
        "state": "NT",
        "timezone": "Australia/Darwin",
        "latitude": -12.46,
        "longitude": 130.84,
    }
    assert "response_timestamp" in result["metadata"]


def test_observation_mapper_converts_units_and_uses_station_fallbacks():
    result = NewApiPayloadMapper.observations_to_legacy(
        {
            "place": {
                "location_hierarchy": {
                    "nearest": {"id": 14015, "name": "Darwin Airport", "distance": 3}
                }
            }
        },
        {
            "obs": {
                "datetime_utc": "2026-07-21T11:00:00Z",
                "temp": {
                    "dry_bulb_1min_cel": 22.6,
                    "apparent_1min_cel": 25.25,
                    "rel_hum_percent": 80,
                },
                "wind": {"speed_10m_mps": 2, "gust_speed_10m_max_mps": 4},
                "precip": {"since_0900lct_total_mm": 1.2},
            },
            "stn": {"identity": {}},
        },
    )

    assert result["data"]["temp"] == 22.6
    assert result["data"]["temp_feels_like"] == 25.3
    assert result["data"]["wind"] == {
        "speed_kilometre": 7,
        "speed_knot": 4,
        "direction": None,
    }
    assert result["data"]["gust"] == {
        "speed_kilometre": 14,
        "speed_knot": 8,
    }
    assert result["data"]["station"] == {
        "bom_id": "14015",
        "name": "Darwin Airport",
        "distance": 3,
    }
    assert result["data"]["rain_since_9am"] == 1.2


def test_observation_mapper_maps_native_weather_measurements():
    data = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {"dry_bulb_1min_cel": 23.6, "dew_pnt_1min_cel": -2.5},
                "pres": {"msl_hpa": 1013.25, "qnh_hpa": 999.5},
                "visibility": {"horiz_m": 750},
                "wind": {"gust_speed_10m_mps": 5, "gust_speed_10m_max_mps": 10},
            }
        },
    )["data"]

    assert data["weather_dew_point"] == -2.5
    assert "dew_point" not in data
    assert data["pressure_msl"] == 1013.25
    assert data["visibility_kilometre"] == 0.75
    assert data["current_gust_speed_kilometre"] == 18
    assert data["gust"]["speed_kilometre"] == 18


@pytest.mark.parametrize("value", [None, True, "12", {}, float("nan"), float("inf")])
def test_observation_mapper_ignores_invalid_optional_measurements(value):
    data = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {"dry_bulb_1min_cel": 23.6, "dew_pnt_1min_cel": value},
                "pres": {"msl_hpa": value},
                "visibility": {"horiz_m": value},
                "wind": {"gust_speed_10m_mps": value, "gust_speed_10m_max_mps": 4},
            }
        },
    )["data"]

    assert data["temp"] == 23.6
    assert data["weather_dew_point"] is None
    assert data["pressure_msl"] is None
    assert data["visibility_kilometre"] is None
    assert data["current_gust_speed_kilometre"] is None
    assert data["gust"]["speed_kilometre"] == 14


def test_observation_mapper_preserves_zero_optional_measurements():
    data = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {"dew_pnt_1min_cel": 0},
                "visibility": {"horiz_m": 0},
                "wind": {"gust_speed_10m_mps": 0, "gust_speed_10m_max_mps": 4},
            }
        },
    )["data"]

    assert data["weather_dew_point"] == 0
    assert data["visibility_kilometre"] == 0
    assert data["current_gust_speed_kilometre"] == 0
    assert data["gust"]["speed_kilometre"] == 0


@pytest.mark.parametrize("group", [None, [], "invalid", 42])
def test_observation_mapper_handles_malformed_optional_groups(group):
    data = NewApiPayloadMapper.observations_to_legacy(
        {}, {"obs": {"pres": group, "visibility": group}}
    )["data"]

    assert data["pressure_msl"] is None
    assert data["visibility_kilometre"] is None


def test_observation_mapper_uses_selected_station_metadata():
    result = NewApiPayloadMapper.observations_to_legacy(
        {
            "place": {
                "location_hierarchy": {
                    "nearest": {"id": "14015", "name": "Nearest", "distance": 100}
                }
            }
        },
        {"obs": {}},
        selected_station={"id": "14016", "name": "Nearby", "distance": 120},
    )

    assert result["data"]["station"] == {
        "bom_id": "14016",
        "name": "Nearby",
        "distance": 120,
    }


@pytest.mark.parametrize("value", [29.8, 29.9, 25.25, 34.35, -2.45, 0.0, None])
def test_observation_mapper_preserves_other_temperature_precision(value):
    temp = dict.fromkeys(
        (
            "dry_bulb_1min_cel",
            "apparent_1min_cel",
            "dry_bulb_max_cel",
            "dry_bulb_min_cel",
        ),
        value,
    )
    data = NewApiPayloadMapper.observations_to_legacy({}, {"obs": {"temp": temp}})[
        "data"
    ]

    assert data["temp"] == value
    expected_feels_like = (
        None
        if value is None
        else float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    )
    assert data["temp_feels_like"] == expected_feels_like
    assert data["max_temp"]["value"] == value
    assert data["min_temp"]["value"] == value


def test_observation_mapper_preserves_missing_temperatures():
    data = NewApiPayloadMapper.observations_to_legacy({}, {"obs": {"temp": {}}})["data"]

    assert data["temp"] is None
    assert data["temp_feels_like"] is None
    assert data["max_temp"]["value"] is None
    assert data["min_temp"]["value"] is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (34.600002, 35),
        (22.25, 22),
        (17.5, 17),
        (32.5, 33),
        (34.5, 35),
        (1.59, 2),
        (1.6, 2),
        (-2.45, -2),
        (-2.5, -3),
        (-1.59, -2),
        (1.5, 1),
        (-1.5, -1),
        (-1.6, -2),
        (0.5, 1),
        (-0.5, -1),
        (0.0000055, 0),
        (0.0, 0),
        (None, None),
    ],
)
def test_forecast_mapper_rounds_all_forecast_temperatures(value, expected):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"temp_max_cel": value, "temp_min_cel": value}},
                }
            ]
        }
    }
    hourly = {
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": "2026-07-22T01:00:00Z",
                        "atm": {"surf_air": {"temp_cel": value}},
                    }
                ]
            }
        ]
    }
    result = NewApiPayloadMapper.forecasts_to_legacy(daily, hourly, None, None, None)
    day = result["daily_forecasts_data"]["data"][0]
    hour = result["hourly_forecasts_data"]["data"][0]
    assert day["temp_max"] == expected
    assert day["temp_min"] == expected
    assert day["now_temp_now"] == expected
    assert day["now_temp_later"] == expected
    assert hour["temp"] == expected


def test_warning_mapper_preserves_warnings_and_handles_empty_list():
    warnings = [{"id": "warning-1"}]

    assert NewApiPayloadMapper.warnings_to_legacy({"warnings": warnings})["data"] == [
        {"id": "warning-1", "icon": "mdi:alert"}
    ]
    assert NewApiPayloadMapper.warnings_to_legacy({"warnings": []})["data"] == []


@pytest.mark.parametrize(
    ("warning_type", "issue_type", "severity", "expected_type", "phase"),
    [
        ("WST", "New", [], "severe_thunderstorm_warning", "new"),
        ("STW", "Final", [], "severe_thunderstorm_warning", "final"),
        ("WSW", "Cancellation", [], "severe_weather_warning", "cancelled"),
        ("SWW", "Update", ["CAN"], "severe_weather_warning", "cancelled"),
        ("WFL", "Update", ["BLWMIN"], "flood_warning", "update"),
        ("WHW", "Alert", ["CAN", "SEV"], "heatwave_warning", "alert"),
        ("WMS", "Update", ["STR", "CAN", "GALE"], "marine_wind_warning", "update"),
        ("WOW", "Alert", ["SECURITE"], "ocean_wind_warning", "alert"),
        ("WFW", "Alert", ["EXT"], "fire_weather_warning", "alert"),
        ("WSG", "Cancel", ["CAN"], "sheep_graziers_warning", "cancelled"),
        ("OTHER", "Update", [], "OTHER", "update"),
    ],
)
def test_warning_mapper_normalizes_known_fields_and_preserves_originals(
    warning_type, issue_type, severity, expected_type, phase
):
    source = {
        "id": "warning-1",
        "type": warning_type,
        "issue_type": issue_type,
        "severity_code": severity,
        "issue_datetime_utc": "2026-07-22T00:00:00Z",
        "expires_datetime_utc": "2026-07-23T00:00:00Z",
        "title": "Warning",
    }

    warning = NewApiPayloadMapper.warnings_to_legacy({"warnings": [source]})["data"][0]

    assert warning["type"] == expected_type
    assert warning["type_code"] == warning_type
    assert warning["phase"] == phase
    assert warning["issue_time"] == source["issue_datetime_utc"]
    assert warning["expiry_time"] == source["expires_datetime_utc"]
    assert warning["title"] == "Warning"
    assert source["type"] == warning_type
    assert warning["severity_code"] == severity
    assert warning["issue_type"] == issue_type


@pytest.mark.parametrize("empty", [True, False])
def test_warning_mapper_snapshot_preserves_fields_and_timestamp(monkeypatch, empty):
    timestamp = "2026-01-01T00:00:00Z"
    monkeypatch.setattr(
        NewApiPayloadMapper, "_timestamp", staticmethod(lambda: timestamp)
    )
    storm = {
        "id": "synthetic-1",
        "type": "WST",
        "issue_datetime_utc": "2026-01-01T00:00:00Z",
        "expires_datetime_utc": None,
        "issue_type": "Update",
        "severity_code": ["STD", "CAN"],
        "custom": {"value": [1, 2]},
    }
    flood = {
        "id": "synthetic-2",
        "type": "WFL",
        "title": "Final synthetic flood warning",
        "issue_type": "Update",
        "severity_code": ["BLWMIN"],
        "area_state_code": None,
    }
    unknown = {"id": "synthetic-3", "type": "UNKNOWN", "phase": "source"}
    payload = {
        "warnings": [] if empty else [storm, flood, unknown],
        "meta": {"ignored": True},
    }
    original = deepcopy(payload)

    result = NewApiPayloadMapper.warnings_to_legacy(payload)

    expected = []
    if not empty:
        expected = [
            {
                **{key: value for key, value in storm.items() if value is not None},
                "type": "severe_thunderstorm_warning",
                "type_code": "WST",
                "short_title": "Severe Thunderstorm Warning",
                "icon": "mdi:weather-lightning",
                "issue_time": storm["issue_datetime_utc"],
                "phase": "update",
            },
            {
                **{key: value for key, value in flood.items() if value is not None},
                "type": "flood_warning",
                "type_code": "WFL",
                "short_title": "Flood Warning",
                "icon": "mdi:home-flood",
                "phase": "update",
            },
            {**unknown, "icon": "mdi:alert", "type_code": "UNKNOWN"},
        ]
    assert result == {
        "metadata": {"response_timestamp": timestamp},
        "data": expected,
    }
    assert payload == original
    if not empty:
        assert result["data"][0] is not storm


def test_forecast_mapper_combines_grid_astro_and_text_payloads():
    result = NewApiPayloadMapper.forecasts_to_legacy(
        {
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
        },
        {
            "meta": {"issue_time_utc": "2026-07-21T10:33:26Z"},
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-07-22T00:00:00Z",
                            "atm": {
                                "surf_air": {
                                    "temp_cel": 22.25,
                                    "wind": {
                                        "speed_10m_avg_mps": 3,
                                        "dirn_10m_deg_t": 225,
                                    },
                                }
                            },
                        }
                    ]
                }
            ],
        },
        {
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
                                        "exceeding_75percentchance_total_mm": 1.2,
                                        "exceeding_25percentchance_total_mm": 5.1,
                                        "precip_any_probability_percent": 50,
                                    },
                                }
                            },
                        }
                    ]
                }
            ]
        },
        {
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
            }
        },
        {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {
                            "surf_air": {
                                "weather": {
                                    "precis_text": "Fine",
                                    "locality_text": "Sunny in Darwin",
                                }
                            }
                        },
                    }
                ]
            }
        },
        None,
        now=datetime.fromisoformat("2026-07-22T00:00:00+00:00"),
    )

    daily = result["daily_forecasts_data"]
    assert daily["metadata"]["issue_time"] == "2026-07-21T10:33:26Z"
    assert daily["data"][0]["temp_max"] == 31
    assert daily["data"][0]["temp_min"] == 21
    assert daily["data"][0]["icon_descriptor"] == "sunny"
    assert daily["data"][0]["uv_category"] == "high"
    assert daily["data"][0]["rain_amount_min"] == 1
    assert daily["data"][0]["rain_amount_max"] == 4
    assert daily["data"][0]["short_text"] == "Fine"
    assert daily["data"][0]["extended_text"] == "Sunny in Darwin"
    assert daily["data"][0]["astronomical_sunrise_time"] == "2026-07-21T21:00:00Z"

    hourly = result["hourly_forecasts_data"]
    assert hourly["metadata"]["issue_time"] == "2026-07-21T10:33:26Z"
    assert hourly["data"][0]["temp"] == 22
    assert hourly["data"][0]["icon_descriptor"] == "rain"
    assert hourly["data"][0]["rain_chance"] == 50
    assert hourly["data"][0]["wind_direction"] == "SW"
    assert hourly["data"][0]["wind_speed_kilometre"] == 11


@pytest.mark.parametrize(
    ("fire_danger", "rating", "default_colour", "dark_mode_colour"),
    [
        ({"rating": "Moderate"}, "Moderate", "#64bf30", "#64bf30"),
        ({"rating": "High"}, "High", "#fedd3a", "#fedd3a"),
        (
            {
                "rating": "Extreme",
                "default_colour": "#123456",
                "dark_mode_colour": "#654321",
            },
            "Extreme",
            "#123456",
            "#654321",
        ),
        (
            {
                "rating": {
                    "fire_district_code": "High",
                    "public_district_code": "Moderate",
                    "fire_behaviour_index": 30,
                }
            },
            "High",
            "#fedd3a",
            "#fedd3a",
        ),
        (
            {
                "rating": {
                    "fire_district_code": None,
                    "public_district_code": "Moderate",
                }
            },
            "Moderate",
            "#64bf30",
            "#64bf30",
        ),
        ({"rating": {"fire_behaviour_index": 20}}, None, None, None),
        (None, None, None, None),
    ],
)
def test_forecast_mapper_preserves_fire_danger_colours(
    fire_danger, rating, default_colour, dark_mode_colour
):
    result = NewApiPayloadMapper.forecasts_to_legacy(
        {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "atm": {"surf_air": {}},
                    }
                ]
            }
        },
        None,
        None,
        None,
        {
            "fcst": {
                "daily": [
                    {
                        "date_utc": "2026-07-22",
                        "terr": {"surf_land": {"fire_danger": fire_danger}},
                    }
                ]
            }
        },
    )

    daily = result["daily_forecasts_data"]["data"][0]
    assert daily["fire_danger"] == rating
    category = daily["fire_danger_category"]
    assert category == {
        "text": rating,
        "default_colour": default_colour,
        "dark_mode_colour": dark_mode_colour,
    }


def test_forecast_mapper_returns_empty_results_when_no_forecasts_are_available():
    result = NewApiPayloadMapper.forecasts_to_legacy(None, None, None, None, None)

    assert result == {
        "daily_forecasts_data": None,
        "hourly_forecasts_data": None,
    }


@pytest.mark.parametrize(
    ("code", "descriptor", "mdi_icon"),
    [
        (1, "sunny", "mdi:weather-sunny"),
        (4, "cloudy", "mdi:weather-cloudy"),
        (6, "hazy", "mdi:weather-hazy"),
        (8, "light_shower", "mdi:weather-light-showers"),
        (9, "windy", "mdi:weather-windy"),
        (10, "fog", "mdi:weather-fog"),
        (11, "shower", "mdi:weather-rainy"),
        (12, "rain", "mdi:weather-pouring"),
        (13, "dusty", "mdi:weather-hazy"),
        (14, "frost", "mdi:snowflake-melt"),
        (15, "snow", "mdi:weather-snowy"),
        (16, "storm", "mdi:weather-lightning-rainy"),
        (17, "light_shower", "mdi:weather-light-showers"),
        (999, None, None),
        (None, None, None),
    ],
)
def test_forecast_mapper_preserves_legacy_icon_descriptors(code, descriptor, mdi_icon):
    weather = {"atm": {"surf_air": {"weather": {"icon_code": code}}}}
    daily = {"fcst": {"daily": [{"date_utc": "2026-07-22", **weather}]}}
    hourly = {"fcst": [{"1hourly": [{"time_utc": "2026-07-22T00:00:00Z"}]}]}
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": "2026-07-22T00:00:00Z",
                        "end_time_utc": "2026-07-22T03:00:00Z",
                        **weather,
                    }
                ]
            }
        ]
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily, hourly, three_hourly, None, None
    )

    for key in ("daily_forecasts_data", "hourly_forecasts_data"):
        row = result[key]["data"][0]
        assert row["icon_descriptor"] == descriptor
        assert row["mdi_icon"] == mdi_icon


@pytest.mark.parametrize("with_astronomy", [True, False])
@pytest.mark.parametrize(
    ("code", "day_icon", "night_icon", "unknown_icon"),
    [
        (
            1,
            ("sunny", "mdi:weather-sunny"),
            ("clear", "mdi:weather-night"),
            ("sunny", "mdi:weather-sunny"),
        ),
        (
            2,
            ("sunny", "mdi:weather-sunny"),
            ("clear", "mdi:weather-night"),
            ("clear", "mdi:weather-night"),
        ),
        (
            3,
            ("partly-cloudy-day", "mdi:weather-partly-cloudy"),
            ("partly-cloudy-night", "mdi:weather-night-partly-cloudy"),
            ("partly_cloudy", "mdi:weather-partly-cloudy"),
        ),
    ],
)
def test_forecast_mapper_day_night_compatibility(
    code, day_icon, night_icon, unknown_icon, with_astronomy
):
    weather = {"atm": {"surf_air": {"weather": {"icon_code": code}}}}
    daily = {"fcst": {"daily": [{"date_utc": "2026-07-22", **weather}]}}
    hourly = {
        "meta": {"local_timezone": "Australia/Darwin"},
        "fcst": [
            {
                "1hourly": [
                    {"time_utc": stamp}
                    for stamp in (
                        "2026-07-21T20:00:00Z",
                        "2026-07-21T21:00:00Z",
                        "2026-07-22T07:00:00Z",
                        "2026-07-22T08:00:00Z",
                    )
                ]
            }
        ],
    }
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {"start_time_utc": start, "end_time_utc": end, **weather}
                    for start, end in (
                        ("2026-07-21T19:00:00Z", "2026-07-21T22:00:00Z"),
                        ("2026-07-22T06:00:00Z", "2026-07-22T09:00:00Z"),
                    )
                ]
            }
        ]
    }
    astronomy = {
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
        }
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        hourly,
        three_hourly,
        astronomy if with_astronomy else None,
        None,
        now=datetime.fromisoformat("2026-07-22T00:00:00+00:00"),
    )

    day = result["daily_forecasts_data"]["data"][0]
    assert (day["icon_descriptor"], day["mdi_icon"]) == day_icon
    expected_current = day_icon[0] if with_astronomy else unknown_icon[0]
    assert day["current_is_daytime"] is (True if with_astronomy else None)
    assert (
        day.get("current_icon_descriptor", day["icon_descriptor"]) == expected_current
    )
    rows = result["hourly_forecasts_data"]["data"]
    expected_nights = [True, False, False, True] if with_astronomy else [None] * 4
    expected_icons = {True: night_icon, False: day_icon, None: unknown_icon}
    assert [row["is_night"] for row in rows] == expected_nights
    assert [(row["icon_descriptor"], row["mdi_icon"]) for row in rows] == [
        expected_icons[night] for night in expected_nights
    ]


@pytest.mark.parametrize(
    ("code", "current_descriptor", "daily_descriptor"),
    [(3, "partly-cloudy-night", "partly-cloudy-day"), (4, "cloudy", "cloudy")],
)
def test_daily_current_icon_at_night(code, current_descriptor, daily_descriptor):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"icon_code": code}}},
                }
            ]
        }
    }
    astronomy = {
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
        }
    }
    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-07-22T09:00:00Z"),
        forecast_timezone="Australia/Brisbane",
    )
    row = result["daily_forecasts_data"]["data"][0]
    assert row["current_icon_descriptor"] == current_descriptor
    assert row["current_is_daytime"] is False
    assert row["icon_descriptor"] == daily_descriptor


def test_forecast_mapper_preserves_first_day_labels_and_precis_text_precedence():
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {
                        "surf_air": {
                            "temp_max_cel": 30,
                            "temp_min_cel": 20,
                        }
                    },
                },
                {
                    "date_utc": "2026-07-23",
                    "atm": {
                        "surf_air": {
                            "temp_max_cel": 29,
                            "temp_min_cel": 19,
                        }
                    },
                },
            ]
        }
    }
    texts = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {
                        "surf_air": {
                            "weather": {
                                "precis_text": "Fallback",
                                "locality_text": "Details",
                            }
                        }
                    },
                },
                {
                    "date_utc": "2026-07-23",
                    "atm": {
                        "surf_air": {
                            "weather": {
                                "precis_text": "Second day",
                            }
                        }
                    },
                },
            ]
        }
    }
    precis = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"precis_text": "Preferred"}}},
                }
            ]
        }
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily, None, None, None, texts, precis
    )

    assert result["hourly_forecasts_data"] is None
    first, second = result["daily_forecasts_data"]["data"]
    assert (first["short_text"], first["extended_text"]) == ("Preferred", "Details")
    assert (first["now_now_label"], first["now_temp_now"]) == ("Max", 30)
    # Tonight's low falls on tomorrow's date.
    assert (first["now_later_label"], first["now_temp_later"]) == ("Overnight Min", 19)
    assert second["short_text"] == "Second day"
    assert (second["now_now_label"], second["now_temp_now"]) == (None, None)
    assert (second["now_later_label"], second["now_temp_later"]) == (None, None)


def test_forecast_mapper_uses_half_open_three_hour_bucket_boundaries():
    hourly = {
        "fcst": [
            {
                "1hourly": [
                    {"time_utc": "2026-07-22T02:59:59Z"},
                    {"time_utc": "2026-07-22T03:00:00Z"},
                    {"time_utc": "2026-07-22T06:00:00Z"},
                ]
            }
        ]
    }
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": "2026-07-22T00:00:00Z",
                        "end_time_utc": "2026-07-22T03:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": 12}}},
                    },
                    {
                        "start_time_utc": "2026-07-22T03:00:00Z",
                        "end_time_utc": "2026-07-22T06:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": 1}}},
                    },
                ]
            }
        ]
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, three_hourly, None, None
    )

    assert [
        row["icon_descriptor"] for row in result["hourly_forecasts_data"]["data"]
    ] == [
        "rain",
        "sunny",
        None,
    ]


def test_forecast_mapper_handles_missing_hourly_buckets_and_null_values():
    result = NewApiPayloadMapper.forecasts_to_legacy(
        None,
        {
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-07-22T00:00:00Z",
                            "atm": {"surf_air": {"temp_cel": None}},
                        }
                    ]
                }
            ]
        },
        None,
        None,
        None,
    )

    assert result["daily_forecasts_data"] is None
    assert result["hourly_forecasts_data"]["data"] == [
        {
            "time": "2026-07-22T00:00:00Z",
            "temp": None,
            "icon_descriptor": None,
            "mdi_icon": None,
            "rain_amount_min": None,
            "rain_amount_max": None,
            "rain_amount_range": None,
            "rain_chance": None,
            "wind_direction": None,
            "wind_speed_kilometre": None,
            "wind_gust_speed_kilometre": None,
            "relative_humidity": None,
            "uv": None,
            "is_night": None,
        }
    ]


def test_forecast_mapper_classifies_hourly_sun_boundaries_across_local_dates_and_dst():
    hourly = {
        "meta": {"local_timezone": "Australia/Melbourne"},
        "fcst": [
            {
                "1hourly": [
                    {"time_utc": stamp}
                    for stamp in (
                        "2026-10-02T19:59:59Z",
                        "2026-10-02T20:00:00Z",
                        "2026-10-03T06:00:00+10:00",
                        "2026-10-03T07:59:59Z",
                        "2026-10-03T08:00:00Z",
                        "2026-10-03T14:30:00Z",
                        "2026-10-03T19:00:00Z",
                        "2026-10-04T08:00:00Z",
                    )
                ]
            }
        ],
    }
    astronomy = {
        "meta": {"local_timezone": "Australia/Melbourne"},
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-10-02T14:00:00Z",
                    "astro": {
                        "sunrise_utc": "2026-10-02T20:00:00Z",
                        "sunset_utc": "2026-10-03T08:00:00Z",
                    },
                },
                {
                    "date_utc": "2026-10-03T14:00:00Z",
                    "astro": {
                        "sunrise_utc": "2026-10-03T19:00:00Z",
                        "sunset_utc": "2026-10-04T08:00:00Z",
                    },
                },
            ]
        },
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, None, astronomy, None
    )

    assert [row["is_night"] for row in result["hourly_forecasts_data"]["data"]] == [
        True,
        False,
        False,
        False,
        True,
        True,
        False,
        True,
    ]


@pytest.mark.parametrize(
    ("hourly_timezone", "astro_timezone", "astro", "hour", "log_message"),
    [
        (None, None, {}, "2026-07-22T00:00:00Z", "timezone is missing"),
        ("invalid/zone", None, {}, "2026-07-22T00:00:00Z", "Invalid forecast timezone"),
        (
            "Australia/Darwin",
            None,
            {},
            "2026-07-22T00:00:00Z",
            "Incomplete or invalid astronomy",
        ),
        (
            "Australia/Darwin",
            None,
            {"sunrise_utc": "2026-07-21T21:00:00Z", "sunset_utc": "bad"},
            "2026-07-22T00:00:00Z",
            "Incomplete or invalid astronomy",
        ),
        (
            "Australia/Darwin",
            None,
            {
                "sunrise_utc": "2026-07-22T08:00:00Z",
                "sunset_utc": "2026-07-21T21:00:00Z",
            },
            "2026-07-22T00:00:00Z",
            "Incomplete or invalid astronomy",
        ),
        (
            "Australia/Darwin",
            None,
            {
                "sunrise_utc": "2026-07-21T21:00:00Z",
                "sunset_utc": "2026-07-22T08:00:00Z",
            },
            "2026-07-22T00:00:00",
            "Invalid hourly forecast time",
        ),
        (
            "Australia/Darwin",
            None,
            {
                "sunrise_utc": "2026-07-21T21:00:00Z",
                "sunset_utc": "2026-07-22T08:00:00Z",
            },
            "2026-07-23T00:00:00Z",
            "No astronomical forecast",
        ),
    ],
)
def test_forecast_mapper_leaves_day_night_unknown_when_data_is_unusable(
    hourly_timezone, astro_timezone, astro, hour, log_message, caplog
):
    hourly = {
        "meta": {"local_timezone": hourly_timezone},
        "fcst": [{"1hourly": [{"time_utc": hour}]}],
    }
    astronomy = {
        "meta": {"local_timezone": astro_timezone},
        "fcst": {"daily": [{"date_utc": "2026-07-22", "astro": astro}]},
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, None, astronomy, None
    )

    assert result["hourly_forecasts_data"]["data"][0]["is_night"] is None
    assert log_message in caplog.text


def test_forecast_mapper_does_not_warn_for_pre_window_local_date_after_midnight(caplog):
    hourly = {
        "meta": {"local_timezone": "Australia/Sydney"},
        "fcst": [
            {
                "1hourly": [
                    {"time_utc": "2026-12-12T12:00:00Z"},  # 23:00+11:00 on 2026-12-12
                    {"time_utc": "2026-12-12T13:00:00Z"},  # 00:00+11:00 on 2026-12-13
                ]
            }
        ],
    }
    astronomy = {
        "meta": {"local_timezone": "Australia/Sydney"},
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-12-12T13:00:00Z",  # 2026-12-13 local
                    "astro": {
                        "sunrise_utc": "2026-12-12T18:37:00Z",
                        "sunset_utc": "2026-12-13T09:02:00Z",
                    },
                }
            ]
        },
    }

    with caplog.at_level("WARNING"):
        result = NewApiPayloadMapper.forecasts_to_legacy(
            None, hourly, None, astronomy, None
        )

    rows = result["hourly_forecasts_data"]["data"]
    assert rows[0]["is_night"] is None
    assert rows[1]["is_night"] is True
    assert "No astronomical forecast" not in caplog.text


def test_forecast_mapper_uses_astronomy_timezone_when_hourly_timezone_is_absent():
    hourly = {"fcst": [{"1hourly": [{"time_utc": "2026-07-22T00:00:00Z"}]}]}
    astronomy = {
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

    result = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, None, astronomy, None
    )

    assert result["hourly_forecasts_data"]["data"][0]["is_night"] is False


def test_forecast_mapper_rejects_duplicate_astronomy_for_the_same_local_date(caplog):
    hourly = {
        "meta": {"local_timezone": "Australia/Darwin"},
        "fcst": [{"1hourly": [{"time_utc": "2026-07-22T00:00:00Z"}]}],
    }
    astronomy = {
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
            * 2
        }
    }

    result = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, None, astronomy, None
    )

    assert result["hourly_forecasts_data"]["data"][0]["is_night"] is None
    assert "Duplicate astronomical forecast" in caplog.text


def test_forecast_mapper_ignores_buckets_missing_time_boundaries():
    result = NewApiPayloadMapper.forecasts_to_legacy(
        None,
        {
            "fcst": [
                {
                    "1hourly": [
                        {
                            "time_utc": "2026-07-22T00:00:00Z",
                            "atm": {"surf_air": {}},
                        }
                    ]
                }
            ]
        },
        {"fcst": [{"3hourly": [{"start_time_utc": None}]}]},
        None,
        None,
    )

    assert result["hourly_forecasts_data"]["data"][0]["icon_descriptor"] is None


@pytest.mark.parametrize(
    ("precip", "daily_range", "hourly_range"),
    [
        ({}, None, None),
        ({"exceeding_75percentchance_total_mm": 2}, None, None),
        ({"exceeding_25percentchance_total_mm": 5}, None, None),
        ({"exceeding_25percentchance_total_mm": 0}, 0, 0),
        ({"exceeding_50percentchance_total_mm": 3}, 3, 3),
        (
            {
                "exceeding_75percentchance_total_mm": 1,
                "exceeding_25percentchance_total_mm": 5,
            },
            "1-5",
            "1 to 5",
        ),
    ],
)
def test_missing_icons_and_rain_bounds_are_not_invented(
    precip, daily_range, hourly_range
):
    weather = {"icon_code": 9999}
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": weather, "precip": precip}},
                }
            ]
        }
    }
    hourly = {"fcst": [{"1hourly": [{"time_utc": "2026-07-22T00:00:00Z"}]}]}
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": "2026-07-22T00:00:00Z",
                        "end_time_utc": "2026-07-22T03:00:00Z",
                        "atm": {"surf_air": {"weather": weather, "precip": precip}},
                    }
                ]
            }
        ]
    }

    mapped = NewApiPayloadMapper.forecasts_to_legacy(
        daily, hourly, three_hourly, None, None
    )
    mapped_daily = mapped["daily_forecasts_data"]
    mapped_hourly = mapped["hourly_forecasts_data"]
    assert mapped_daily is not None
    assert mapped_hourly is not None
    day = mapped_daily["data"][0]
    hour = mapped_hourly["data"][0]
    assert day["icon_descriptor"] is None
    assert day["mdi_icon"] is None
    assert hour["icon_descriptor"] is None
    assert hour["mdi_icon"] is None
    assert day["rain_amount_range"] == daily_range
    assert hour["rain_amount_range"] == hourly_range


def _now_block_payloads(*, today_min=None):
    """Two Perth days as BOM's new API sends them mid-afternoon.

    BOM drops today's minimum once the day is under way; tonight's low
    is on tomorrow's date.
    """
    today_air = {"temp_max_cel": 24.8}
    if today_min is not None:
        today_air["temp_min_cel"] = today_min
    daily = {
        "fcst": {
            "daily": [
                {"date_utc": "2026-12-09T16:00:00Z", "atm": {"surf_air": today_air}},
                {
                    "date_utc": "2026-12-10T16:00:00Z",
                    "atm": {"surf_air": {"temp_min_cel": 17.5, "temp_max_cel": 24.4}},
                },
            ]
        }
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-12-09T16:00:00Z",
                    "astro": {
                        "sunrise_utc": "2026-12-09T21:05:00Z",
                        "sunset_utc": "2026-12-10T11:15:00Z",
                    },
                }
            ]
        }
    }
    return daily, astronomy


def _day0_at(now, **kwargs):
    daily, astronomy = _now_block_payloads(**kwargs)
    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily, None, None, astronomy, None, now=datetime.fromisoformat(now)
    )
    return result["daily_forecasts_data"]["data"][0]


def test_now_block_daytime_takes_overnight_min_from_tomorrow():
    day = _day0_at("2026-12-10T05:30:00+00:00")  # 13:30 AWST

    assert (day["now_now_label"], day["now_temp_now"]) == ("Max", 25)
    assert (day["now_later_label"], day["now_temp_later"]) == ("Overnight Min", 17)


def test_now_block_after_sunset_moves_on_to_tomorrow():
    day = _day0_at("2026-12-10T12:00:00+00:00")  # 20:00 AWST

    assert (day["now_now_label"], day["now_temp_now"]) == ("Overnight Min", 17)
    assert (day["now_later_label"], day["now_temp_later"]) == ("Tomorrow's Max", 24)


def test_now_block_before_sunrise_uses_this_mornings_min():
    day = _day0_at("2026-12-09T19:00:00+00:00", today_min=16.2)  # 03:00 AWST

    assert (day["now_now_label"], day["now_temp_now"]) == ("Max", 25)
    assert (day["now_later_label"], day["now_temp_later"]) == ("Overnight Min", 16)
    assert day["temp_min"] == 16


@pytest.mark.parametrize(
    ("code", "now", "icon"),
    [
        (1, "2026-12-09T19:00:00+00:00", ("clear", "mdi:weather-night")),
        (1, "2026-12-10T05:30:00+00:00", ("sunny", "mdi:weather-sunny")),
        (1, "2026-12-10T12:00:00+00:00", ("clear", "mdi:weather-night")),
        (12, "2026-12-10T12:00:00+00:00", ("rain", "mdi:weather-pouring")),
    ],
)
def test_only_todays_clear_sky_icon_follows_day_and_night(code, now, icon):
    daily, astronomy = _now_block_payloads()
    for item in daily["fcst"]["daily"]:
        item["atm"]["surf_air"]["weather"] = {"icon_code": code}
    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily, None, None, astronomy, None, now=datetime.fromisoformat(now)
    )
    today, tomorrow = result["daily_forecasts_data"]["data"]

    assert today.get("current_icon_descriptor", today["icon_descriptor"]) == icon[0]
    assert (today["icon_descriptor"], today["mdi_icon"]) == (
        ("rain", "mdi:weather-pouring")
        if code == 12
        else ("sunny", "mdi:weather-sunny")
    )
    assert tomorrow["icon_descriptor"] == ("rain" if code == 12 else "sunny")


@pytest.mark.parametrize(
    ("now", "icons"),
    [
        # 20:00 AWST the evening before: day 0 is already tomorrow.
        ("2026-12-09T12:00:00+00:00", ["sunny", "sunny"]),
        # 00:30 AWST: day 0 is still yesterday.
        ("2026-12-10T16:30:00+00:00", ["sunny", "clear"]),
    ],
)
def test_night_icon_follows_the_date_when_day_0_is_not_today(now, icons):
    daily, astronomy = _now_block_payloads()
    for item in daily["fcst"]["daily"]:
        item["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    astronomy["fcst"]["daily"].append(
        {
            "date_utc": "2026-12-10T16:00:00Z",
            "astro": {
                "sunrise_utc": "2026-12-10T21:05:00Z",
                "sunset_utc": "2026-12-11T11:15:00Z",
            },
        }
    )
    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily, None, None, astronomy, None, now=datetime.fromisoformat(now)
    )

    days = result["daily_forecasts_data"]["data"]
    assert [
        day.get("current_icon_descriptor", day["icon_descriptor"]) for day in days
    ] == icons
    assert [day["icon_descriptor"] for day in days] == ["sunny", "sunny"]


@pytest.mark.parametrize(
    ("timezone", "expected"),
    [
        ("Australia/Brisbane", ["clear", "sunny"]),
        (None, ["clear", "clear"]),
        ("Invalid/Timezone", ["clear", "clear"]),
    ],
)
def test_missing_astronomy_preserves_original_icon_when_day_night_unknown(
    timezone, expected
):
    daily = {
        "fcst": {
            "daily": [
                {"date_utc": day, "atm": {"surf_air": {"weather": {"icon_code": 2}}}}
                for day in ("2026-07-22", "2026-07-23")
            ]
        }
    }

    rows = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        None,
        None,
        now=datetime.fromisoformat("2026-07-21T19:00:00+00:00"),
        forecast_timezone=timezone,
    )["daily_forecasts_data"]["data"]

    assert [row["current_icon_descriptor"] for row in rows] == expected
    assert [row["icon_descriptor"] for row in rows] == ["sunny", "sunny"]


@pytest.mark.parametrize("astro_date", ["2026-07-21T14:00:00Z", "20260722"])
def test_daily_icon_matches_astronomy_by_local_date(astro_date):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"icon_code": 1}}},
                }
            ]
        }
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": astro_date,
                    "astro": {
                        "sunrise_utc": "2026-07-21T21:00:00Z",
                        "sunset_utc": "2026-07-22T08:00:00Z",
                    },
                }
            ]
        }
    }

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-07-21T19:00:00+00:00"),
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == "clear"
    assert (day["icon_descriptor"], day["mdi_icon"]) == ("sunny", "mdi:weather-sunny")


@pytest.mark.parametrize(
    "astro",
    [
        {"sunrise_utc": None, "sunset_utc": "2026-07-21T21:00:00Z"},
        {"sunrise_utc": "bad", "sunset_utc": "2026-07-21T21:00:00Z"},
        {
            "sunrise_utc": "2026-07-22T08:00:00Z",
            "sunset_utc": "2026-07-21T21:00:00Z",
        },
        {
            "sunrise_utc": "2026-07-22T21:00:00Z",
            "sunset_utc": "2026-07-23T08:00:00Z",
        },
    ],
)
@pytest.mark.parametrize(("code", "expected"), [(1, "sunny"), (2, "clear")])
def test_daily_icon_preserves_original_for_invalid_astronomy(
    astro, code, expected, caplog
):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"icon_code": code}}},
                }
            ]
        }
    }
    astronomy = {"fcst": {"daily": [{"date_utc": "2026-07-22", "astro": astro}]}}

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-07-22T00:00:00+00:00"),
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == expected
    assert (day["icon_descriptor"], day["mdi_icon"]) == ("sunny", "mdi:weather-sunny")
    assert "Incomplete or invalid astronomy" in caplog.text


def test_duplicate_astronomy_for_local_day_preserves_original_icon(caplog):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"icon_code": 1}}},
                }
            ]
        }
    }
    astro = {
        "sunrise_utc": "2026-07-21T21:00:00Z",
        "sunset_utc": "2026-07-22T08:00:00Z",
    }
    astronomy = {
        "fcst": {
            "daily": [
                {"date_utc": "2026-07-22", "astro": astro},
                {"date_utc": "2026-07-21T14:00:00Z", "astro": astro},
            ]
        }
    }

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-07-21T19:00:00+00:00"),
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == "sunny"
    assert "Duplicate astronomical forecast" in caplog.text


@pytest.mark.parametrize(
    ("astro", "expected"),
    [
        (
            {
                "sunrise_utc": "2026-12-09T21:05:00Z",
                "sunset_utc": "2026-12-10T11:15:00Z",
            },
            "clear",
        ),
        (
            {
                "sunrise_utc": "2026-12-08T21:05:00Z",
                "sunset_utc": "2026-12-09T11:15:00Z",
            },
            "sunny",
        ),
        ({"sunrise_utc": "2026-12-09T21:05:00Z"}, "sunny"),
    ],
)
def test_timestamp_without_timezone_only_uses_solar_times_within_its_window(
    astro, expected
):
    daily, astronomy = _now_block_payloads()
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    astronomy["fcst"]["daily"][0]["astro"] = astro

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-12-09T19:00:00+00:00"),
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == expected


@pytest.mark.parametrize("duplicate", [False, True])
def test_timestamp_without_timezone_detects_duplicate_equivalent_astronomy(duplicate):
    daily, astronomy = _now_block_payloads()
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    entry = astronomy["fcst"]["daily"][0]
    equivalent = {**entry, "date_utc": "2026-12-10T00:00:00+08:00"}
    astronomy["fcst"]["daily"] = [entry, equivalent] if duplicate else [equivalent]

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-12-09T19:00:00+00:00"),
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == ("sunny" if duplicate else "clear")


@pytest.mark.parametrize(
    "dates",
    [
        ("2026-07-21", "2026-07-22", "2026-07-23"),
        ("20260721", "20260722", "20260723"),
        ("2026-W30-2", "2026-W30-3", "2026-W30-4"),
    ],
)
@pytest.mark.parametrize(
    ("now", "icons"),
    [
        ("2026-07-21T19:00:00+00:00", ["sunny", "clear", "sunny"]),
        ("2026-07-21T21:00:00+00:00", ["sunny", "sunny", "sunny"]),
        ("2026-07-22T08:30:00+00:00", ["sunny", "clear", "sunny"]),
        ("2026-07-22T14:00:00+00:00", ["sunny", "sunny", "clear"]),
    ],
)
def test_date_only_night_icons_follow_local_calendar_day(now, icons, dates):
    daily = {
        "fcst": {
            "daily": [
                {"date_utc": day, "atm": {"surf_air": {"weather": {"icon_code": 1}}}}
                for day in dates
            ]
        }
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": day,
                    "astro": {
                        "sunrise_utc": sunrise,
                        "sunset_utc": sunset,
                    },
                }
                for day, sunrise, sunset in (
                    (dates[0], "2026-07-20T21:00:00Z", "2026-07-21T08:00:00Z"),
                    (dates[1], "2026-07-21T21:00:00Z", "2026-07-22T08:00:00Z"),
                    (dates[2], "2026-07-22T21:00:00Z", "2026-07-23T08:00:00Z"),
                )
            ]
        }
    }
    mapped = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat(now),
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]["data"]

    assert [day["current_icon_descriptor"] for day in mapped] == icons
    assert mapped[1]["date"] == "2026-07-22T00:00:00Z"
    assert [day["mdi_icon"] for day in mapped] == ["mdi:weather-sunny"] * 3


@pytest.mark.parametrize(
    "dates",
    [
        ("2026-10-03T14:00:00Z", "2026-10-04T13:00:00Z"),
        ("2026-10-04T00:00:00+10:00", "2026-10-05T00:00:00+11:00"),
    ],
)
def test_night_icons_use_local_date_across_daylight_saving_transition(dates):
    daily, astronomy = _now_block_payloads()
    for item, day in zip(daily["fcst"]["daily"], dates, strict=True):
        item["date_utc"] = day
        item["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    astronomy["fcst"]["daily"] = [
        {
            "date_utc": day,
            "astro": {"sunrise_utc": sunrise, "sunset_utc": sunset},
        }
        for day, sunrise, sunset in (
            (dates[0], "2026-10-03T20:00:00Z", "2026-10-04T08:00:00Z"),
            (dates[1], "2026-10-04T19:00:00Z", "2026-10-05T08:00:00Z"),
        )
    ]
    days = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-10-04T13:30:00+00:00"),
        forecast_timezone="Australia/Melbourne",
    )["daily_forecasts_data"]["data"]

    assert [day["current_icon_descriptor"] for day in days] == ["sunny", "clear"]


@pytest.mark.parametrize("timezone", [None, "", "invalid/timezone"])
def test_date_only_night_icon_without_valid_timezone_is_unchanged(timezone, caplog):
    daily, astronomy = _now_block_payloads()
    daily["fcst"]["daily"][0]["date_utc"] = "2026-12-10"
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    astronomy["fcst"]["daily"][0]["date_utc"] = "2026-12-10"
    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-12-10T12:00:00+00:00"),
        forecast_timezone=timezone,
    )["daily_forecasts_data"]["data"][0]

    assert day["icon_descriptor"] == "sunny"
    assert "timezone" in caplog.text


@pytest.mark.parametrize("mismatch", [False, True])
def test_date_only_night_icon_uses_forecast_timezone_with_astro_timezone_metadata(
    mismatch, caplog
):
    daily, astronomy = _now_block_payloads()
    daily["fcst"]["daily"][0]["date_utc"] = "2026-12-10"
    daily["fcst"]["daily"][0]["atm"]["surf_air"]["weather"] = {"icon_code": 1}
    daily["meta"] = {"local_timezone": "Australia/Brisbane"}
    astronomy["fcst"]["daily"][0]["date_utc"] = "2026-12-10"
    astronomy["meta"] = {
        "local_timezone": "Australia/Darwin" if mismatch else "Australia/Brisbane"
    }

    day = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-12-09T19:00:00+00:00"),
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]["data"][0]

    assert day["current_icon_descriptor"] == "clear"
    if mismatch:
        assert "timezones do not match" not in caplog.text


def test_hourly_night_icon_uses_hourly_timezone_with_astro_timezone_metadata():
    hourly = {
        "meta": {"local_timezone": "Australia/Brisbane"},
        "fcst": [
            {"1hourly": [{"time_utc": "2026-07-21T20:30:00Z"}]},
        ],
    }
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": "2026-07-21T20:00:00Z",
                        "end_time_utc": "2026-07-21T23:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": 1}}},
                    }
                ]
            }
        ]
    }
    astronomy = {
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

    hourly_row = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, three_hourly, astronomy, None
    )["hourly_forecasts_data"]["data"][0]

    assert hourly_row["is_night"] is True
    assert hourly_row["icon_descriptor"] == "clear"


def test_naive_now_is_taken_as_utc():
    day = _day0_at("2026-12-10T12:00:00")  # 20:00 AWST, no tzinfo

    assert day["now_now_label"] == "Overnight Min"


def test_single_day_forecast_leaves_overnight_values_empty():
    daily, astronomy = _now_block_payloads()
    del daily["fcst"]["daily"][1]
    result = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=datetime.fromisoformat("2026-12-10T05:30:00+00:00"),
    )
    day = result["daily_forecasts_data"]["data"][0]

    assert (day["now_now_label"], day["now_temp_now"]) == ("Max", 25)
    assert day["now_temp_later"] is None
    assert day["temp_min"] is None


def test_missing_day0_minimum_falls_back_to_overnight_min():
    day = _day0_at("2026-12-10T05:30:00+00:00")

    assert day["temp_min"] == 17


def test_day0_minimum_from_bom_is_kept():
    day = _day0_at("2026-12-10T05:30:00+00:00", today_min=16.2)

    assert day["temp_min"] == 16


class SequenceSession:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, *, params=None, headers=None):
        self.calls.append(params)
        return Response(self.payloads.pop(0))


def _station_params(station_ids):
    return [("bom_stn_num", station_id) for station_id in station_ids] + [
        ("include_qc_results", "false")
    ]


@pytest.mark.asyncio
async def test_latest_observations_list_batches_more_than_ten_stations():
    station_ids = [str(station) for station in range(1, 12)]
    rows = [{"stn": {"identity": {"bom_stn_num": s}}} for s in station_ids]
    session = SequenceSession(
        {"meta": {"page": 1}, "obs_list": rows[:10]}, {"obs_list": rows[10:]}
    )

    result = await NewApiClient(session).latest_observations_list(station_ids)

    assert session.calls == [
        _station_params(station_ids[:10]),
        _station_params(station_ids[10:]),
    ]
    assert result == {"meta": {"page": 1}, "obs_list": rows}


@pytest.mark.asyncio
async def test_latest_observations_list_returns_malformed_batch_unmerged():
    station_ids = [str(station) for station in range(1, 12)]
    session = SequenceSession({"obs_list": []}, {"errors": []})

    result = await NewApiClient(session).latest_observations_list(station_ids)

    assert result == {"errors": []}


@pytest.mark.parametrize(
    ("day_date", "now", "timezone", "daily_code", "hourly_code", "hours", "expected"),
    [
        # 23:58 AWST: skip an earlier hour and a future hour.
        pytest.param(
            "2026-12-14T16:00:00Z",
            "15:58",
            "Australia/Perth",
            None,
            1,
            (12, 15, 16),
            "sunny",
            id="late-night-utc-date",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            1,
            (16, 15, 12),
            "sunny",
            id="date-only-unordered-hours",
        ),
        pytest.param(
            "2026-12-15",
            "15:00",
            "Australia/Perth",
            None,
            1,
            (14, 15, 16),
            "sunny",
            id="hour-start-inclusive",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            2,
            (15,),
            "sunny",
            id="clear-night-to-daily-sunny",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            3,
            (15,),
            "partly-cloudy-day",
            id="partly-cloudy-night-to-daily-day",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            12,
            (15,),
            "rain",
            id="rain-unchanged-at-night",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            12,
            1,
            (15,),
            "rain",
            id="preserve-daily-icon",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            None,
            (15, 16),
            None,
            id="missing-hourly-icon",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            9999,
            (15,),
            None,
            id="unknown-hourly-icon",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            9999,
            1,
            (15,),
            "sunny",
            id="unknown-daily-icon",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            1,
            (14, 16),
            None,
            id="no-current-hour",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            1,
            (),
            None,
            id="empty-hourly-forecast",
        ),
        pytest.param(
            "2026-12-15",
            "16:00",
            "Australia/Perth",
            None,
            1,
            (15, 16),
            None,
            id="yesterday-at-midnight",
        ),
        pytest.param(
            "2026-12-16",
            "16:00",
            "Australia/Perth",
            None,
            1,
            (15, 16),
            "cloudy",
            id="new-day-at-midnight",
        ),
        pytest.param(
            "2026-12-16",
            "15:58",
            "Australia/Perth",
            None,
            1,
            (15,),
            None,
            id="future-day",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            None,
            None,
            1,
            (15,),
            None,
            id="missing-timezone",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Invalid/Timezone",
            None,
            1,
            (15,),
            None,
            id="invalid-timezone",
        ),
        pytest.param(
            "2026-12-15",
            "15:58",
            "Australia/Perth",
            None,
            1,
            ("invalid", "2026-12-15T15:00:00"),
            None,
            id="invalid-hourly-timestamps",
        ),
    ],
)
def test_day_zero_icon_fallback(
    day_date, now, timezone, daily_code, hourly_code, hours, expected
):
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": day_date,
                    "atm": {"surf_air": {"weather": {"icon_code": daily_code}}},
                },
                {"date_utc": "2026-12-17"},
            ]
        }
    }
    hourly = {
        "meta": {"local_timezone": timezone},
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": f"2026-12-15T{hour:02d}:00:00Z"
                        if isinstance(hour, int)
                        else hour
                    }
                    for hour in hours
                ]
            }
        ],
    }
    three_hourly = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": f"2026-12-15T{start:02d}:00:00Z",
                        "end_time_utc": f"2026-12-15T{end:02d}:00:00Z",
                        "atm": {"surf_air": {"weather": {"icon_code": code}}},
                    }
                    for start, end, code in (
                        (10, 13, 12),
                        (13, 16, hourly_code),
                        (16, 19, 4),
                    )
                ]
            }
        ]
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-12-15",
                    "astro": {
                        "sunrise_utc": "2026-12-14T21:05:00Z",
                        "sunset_utc": "2026-12-15T11:15:00Z",
                    },
                }
            ]
        }
    }
    mapped = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        hourly,
        three_hourly,
        astronomy,
        None,
        now=datetime.fromisoformat(f"2026-12-15T{now}:00Z"),
        forecast_timezone=timezone,
    )
    today, future = mapped["daily_forecasts_data"]["data"]
    expected_mdi = {
        None: None,
        "clear": "mdi:weather-night",
        "sunny": "mdi:weather-sunny",
        "partly-cloudy-day": "mdi:weather-partly-cloudy",
        "partly-cloudy-night": "mdi:weather-night-partly-cloudy",
        "cloudy": "mdi:weather-cloudy",
        "rain": "mdi:weather-pouring",
    }
    assert (today["icon_descriptor"], today["mdi_icon"]) == (
        expected,
        expected_mdi[expected],
    )
    assert (future["icon_descriptor"], future["mdi_icon"]) == (None, None)
    if expected is not None and daily_code in (None, 9999):
        instant = datetime.fromisoformat(f"2026-12-15T{now}:00Z")
        # Daily presentation must not alter the original nighttime hourly row.
        expected_hourly = {
            "sunny": "clear",
            "partly-cloudy-day": "partly-cloudy-night",
        }.get(expected, expected)
        current_hour = next(
            row
            for row in mapped["hourly_forecasts_data"]["data"]
            if datetime.fromisoformat(row["time"])
            <= instant
            < datetime.fromisoformat(row["time"]) + timedelta(hours=1)
        )
        assert (current_hour["icon_descriptor"], current_hour["mdi_icon"]) == (
            expected_hourly,
            expected_mdi[expected_hourly],
        )
        assert today["current_icon_descriptor"] is None
        cache = {
            key: {"timestamp": instant.timestamp()}
            for key in ("daily_forecasts", "hourly_forecasts")
        }
        assert resolve_condition(
            mapped["daily_forecasts_data"],
            mapped["hourly_forecasts_data"],
            cache,
            timezone,
            expected_mdi,
            instant,
        ) == (expected_hourly, "hourly")
        # A daily fallback must never mask an expired hourly cache.
        cache.pop("hourly_forecasts")
        assert resolve_condition(
            mapped["daily_forecasts_data"],
            mapped["hourly_forecasts_data"],
            cache,
            timezone,
            expected_mdi,
            instant,
        ) == (None, "unavailable")
