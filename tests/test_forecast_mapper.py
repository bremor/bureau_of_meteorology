"""Exercise forecast transformations directly, without transport or HA."""

import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.forecast_mapper import map_forecasts
from PyBoM.mapping_utils import (
    format_uv_category,
    parse_utc_timestamp,
    speed_mps_to_kmh,
)


@pytest.mark.parametrize(
    ("temperature", "rounded"),
    [(2.5, 3), (1.5, 1), (-2.5, -3), (-1.5, -1), (-2.45, -2), (None, None)],
)
@pytest.mark.parametrize(
    ("precip", "bounds", "daily_range", "hourly_range"),
    [
        (
            {
                "exceeding_75percentchance_total_mm": 1.9,
                "exceeding_25percentchance_total_mm": 4.5,
            },
            (1, 4),
            "1-4",
            "1 to 4",
        ),
        ({"exceeding_50percentchance_total_mm": 2.0}, (2, 2), 2, 2),
        ({"exceeding_25percentchance_total_mm": 0.0}, (0, 0), 0, 0),
        ({"exceeding_25percentchance_total_mm": 3.0}, (None, 3), None, None),
        ({}, (None, None), None, None),
    ],
)
def test_forecast_mapping_preserves_rounding_and_night_fallback(
    temperature, rounded, precip, bounds, daily_range, hourly_range
):
    now = datetime(2026, 12, 30, 12, 30, tzinfo=UTC)
    meta = {
        "local_timezone": "Australia/Brisbane",
        "issue_time_utc": "2026-12-30T12:00:00Z",
    }
    daily = {
        "meta": meta,
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-12-30",
                    "atm": {
                        "surf_air": {
                            "temp_max_cel": temperature,
                            "temp_min_cel": temperature,
                            "precip": precip,
                            "radiation": {"uv_clear_sky_max_code": 8},
                        }
                    },
                }
            ]
        },
    }
    hourly = {
        "meta": meta,
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": "2026-12-30T12:00:00Z",
                        "atm": {
                            "surf_air": {
                                "temp_cel": temperature,
                                "wind": {
                                    "speed_10m_avg_mps": 1.25,
                                    "gust_speed_10m_max_mps": 3.75,
                                },
                            }
                        },
                    }
                ]
            }
        ],
    }
    buckets = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": "2026-12-30T12:00:00Z",
                        "end_time_utc": "2026-12-30T15:00:00Z",
                        "atm": {
                            "surf_air": {"weather": {"icon_code": 3}, "precip": precip}
                        },
                    }
                ]
            }
        ]
    }
    astro = {
        "meta": meta,
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-12-30",
                    "astro": {
                        "sunrise_utc": "2026-12-30T05:00:00+10:00",
                        "sunset_utc": "2026-12-30T19:00:00+10:00",
                    },
                }
            ]
        },
    }
    inputs = (daily, hourly, buckets, astro, None)
    original = deepcopy(inputs)
    mapped = map_forecasts(*inputs, now=now)
    day = mapped["daily_forecasts_data"]["data"][0]
    hour = mapped["hourly_forecasts_data"]["data"][0]
    assert day["temp_max"] == day["temp_min"] == hour["temp"] == rounded
    assert day["icon_descriptor"] == "partly-cloudy-day"
    assert day["current_icon_descriptor"] is None
    assert hour["icon_descriptor"] == "partly-cloudy-night"
    assert hour["is_night"] is True
    assert hour["wind_speed_kilometre"] == 4
    assert hour["wind_gust_speed_kilometre"] == 14
    assert day["uv_category"] == "veryhigh"
    assert format_uv_category(day["uv_category"]) == "Very High"
    for row in (day, hour):
        assert (row["rain_amount_min"], row["rain_amount_max"]) == bounds
    assert day["rain_amount_range"] == daily_range
    assert hour["rain_amount_range"] == hourly_range
    assert inputs == original


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("2026-12-30T12:00:00Z", datetime(2026, 12, 30, 12, tzinfo=UTC)),
        ("2026-12-30T22:00:00+10:00", datetime(2026, 12, 30, 12, tzinfo=UTC)),
        ("2026-12-30T08:30:00-03:30", datetime(2026, 12, 30, 12, tzinfo=UTC)),
        ("2026-12-30T12:00:00", None),
        ("2026-12-30", None),
        ("invalid", None),
        (None, None),
        (42, None),
    ],
)
def test_strict_timestamp_contract(stamp, expected):
    assert parse_utc_timestamp(stamp) == expected


@pytest.mark.parametrize(
    ("speed", "expected"), [(None, None), (0, 0), (1.25, 4), (3.75, 14), (-1.25, -4)]
)
def test_shared_speed_rounding(speed, expected):
    assert speed_mps_to_kmh(speed) == expected


@pytest.mark.parametrize(
    ("category", "expected"),
    [("low", "Low"), ("veryhigh", "Very High"), ("custom UV", "Custom Uv")],
)
def test_uv_display_preserves_unknown_strings(category, expected):
    assert format_uv_category(category) == expected


@pytest.mark.parametrize(
    ("hour_time", "bucket_start", "bucket_end"),
    [
        (
            "2026-12-30T12:00:00+00:00",
            "2026-12-30T12:00:00Z",
            "2026-12-30T15:00:00Z",
        ),
        (
            "2026-12-30T22:00:00+10:00",
            "2026-12-30T12:00:00Z",
            "2026-12-30T15:00:00Z",
        ),
        (
            "2026-12-30T12:00:00.000Z",
            "2026-12-30T12:00:00Z",
            "2026-12-30T15:00:00Z",
        ),
        (
            "2026-12-30T12:00:00Z",
            "2026-12-30T22:00:00+10:00",
            "2026-12-31T01:00:00+10:00",
        ),
    ],
)
def test_hourly_bucket_matches_equivalent_utc_instants(
    hour_time, bucket_start, bucket_end
):
    hourly = {
        "meta": {"local_timezone": "Australia/Brisbane"},
        "fcst": [{"1hourly": [{"time_utc": hour_time}]}],
    }
    buckets = {
        "fcst": [
            {
                "3hourly": [
                    {
                        "start_time_utc": bucket_start,
                        "end_time_utc": bucket_end,
                        "atm": {
                            "surf_air": {
                                "weather": {"icon_code": 3},
                                "precip": {"precip_any_probability_percent": 40},
                            }
                        },
                    }
                ]
            }
        ]
    }
    mapped = map_forecasts(None, hourly, buckets, None, None)
    hour = mapped["hourly_forecasts_data"]["data"][0]
    assert hour["icon_descriptor"] == "partly_cloudy"
    assert hour["rain_chance"] == 40
