"""Exercise observation mapping directly, without Home Assistant or HTTP."""

import sys
from copy import deepcopy
from pathlib import Path

import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.observation_mapper import map_observations


@pytest.mark.parametrize(
    ("temperature", "feels_like"),
    [(25.25, 25.3), (-2.45, -2.5), (0.0, 0.0), (None, None)],
)
def test_observation_snapshot_preserves_precision(temperature, feels_like):
    observed = "2026-12-30T23:00:00+10:00"
    response = "2026-12-30T13:01:00Z"
    payload = {
        "obs": {
            "datetime_utc": observed,
            "temp": {
                "dry_bulb_1min_cel": temperature,
                "apparent_1min_cel": temperature,
                "dew_pnt_1min_cel": -3.125,
                "dry_bulb_max_cel": temperature,
                "dry_bulb_min_cel": temperature,
                "dry_bulb_max_time_utc": observed,
            },
            "wind": {
                "speed_10m_avg_mps": 1.25,
                "dirn_10m_deg_t": 270,
                "gust_speed_10m_max_mps": 3.75,
            },
            "visibility": {"horiz_m": 1250},
            "pres": {"msl_hpa": 1012.125},
            "precip": {"since_0900lct_total_mm": 0.125},
        }
    }
    original = deepcopy(payload)
    result = map_observations(
        {},
        payload,
        selected_station={"id": "123", "name": "Station", "distance": 0},
        timestamp=lambda: response,
    )
    assert result == {
        "metadata": {
            "response_timestamp": response,
            "issue_time": observed,
            "observation_time": observed,
        },
        "data": {
            "temp": temperature,
            "temp_feels_like": feels_like,
            "weather_dew_point": -3.125,
            "pressure_msl": 1012.125,
            "visibility_kilometre": 1.25,
            "current_gust_speed_kilometre": None,
            "wind": {"speed_kilometre": 4, "speed_knot": 2, "direction": "W"},
            "gust": {"speed_kilometre": 14, "speed_knot": 7},
            "max_temp": {"time": observed, "value": temperature},
            "min_temp": {"time": None, "value": temperature},
            "rain_since_9am": 0.125,
            "humidity": None,
            "station": {"bom_id": "123", "name": "Station", "distance": 0},
        },
    }
    assert payload == original


def test_current_gust_zero_takes_precedence_over_maximum():
    data = map_observations(
        {},
        {"obs": {"wind": {"gust_speed_10m_mps": 0, "gust_speed_10m_max_mps": 5}}},
    )["data"]
    assert data["current_gust_speed_kilometre"] == 0
    assert data["gust"] == {"speed_kilometre": 0, "speed_knot": 0}
