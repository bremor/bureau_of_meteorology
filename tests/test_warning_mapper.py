"""HA-independent characterization of V2 warning list validation and mapping."""

import sys
from copy import deepcopy
from pathlib import Path

import pytest

# Import the pure PyBoM module without loading the HA integration initializer.
PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_mapper import map_warning_list, valid_warning_list


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (None, False),
        ([], False),
        ({}, False),
        ({"warnings": None}, False),
        ({"warnings": {}}, False),
        ({"warnings": [None]}, False),
        ({"warnings": [{}]}, False),
        ({"warnings": [{"id": None}]}, False),
        ({"warnings": [{"id": 1}]}, False),
        ({"warnings": [{"id": ""}]}, False),
        ({"warnings": [{"id": " \t"}]}, False),
        ({"warnings": [{"id": "x"}, {}]}, False),
        ({"warnings": []}, True),
        ({"warnings": [{"id": " x ", "type": None}]}, True),
        ({"warnings": [{"id": "x"}, {"id": "x"}]}, True),
    ],
)
def test_valid_warning_list_existing_rules(payload, expected):
    assert valid_warning_list(payload) is expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, {}),
        ({"type": None}, {"type": None}),
        ({"type": "WST"}, {"type": "severe_thunderstorm_warning"}),
        ({"type": "STW"}, {"type": "severe_thunderstorm_warning"}),
        ({"type": "WSW"}, {"type": "severe_weather_warning"}),
        ({"type": "SWW"}, {"type": "severe_weather_warning"}),
        ({"type": "WFL"}, {"type": "flood_warning"}),
        ({"type": "WMS"}, {"type": "marine_wind_warning"}),
        ({"type": "WHW"}, {"type": "heatwave_warning"}),
        ({"type": "WOW"}, {"type": "ocean_wind_warning"}),
        ({"type": "WFW"}, {"type": "fire_weather_warning"}),
        ({"type": "WSG"}, {"type": "sheep_graziers_warning"}),
        ({"type": "UNKNOWN"}, {"type": "UNKNOWN"}),
        ({"type": "flood_watch"}, {"type": "flood_watch"}),
        ({"type": "hazardous_surf_warning"}, {"type": "hazardous_surf_warning"}),
        ({"type": "wfl"}, {"type": "wfl"}),
        ({"type": ""}, {"type": ""}),
        ({"type": 123}, {"type": 123}),
        ({"issue_type": "Alert"}, {"phase": "alert"}),
        ({"issue_type": "Final"}, {"phase": "final"}),
        ({"issue_type": "Cancellation"}, {"phase": "cancelled"}),
        ({"issue_type": "Update", "severity_code": "CAN"}, {"phase": "cancelled"}),
        ({"severity_code": ["STD", "CAN"]}, {"phase": "cancelled"}),
        ({"issue_type": "Update", "severity_code": None}, {"phase": "update"}),
        ({"phase": "source", "severity_code": 1}, {"phase": "source"}),
        ({"issue_datetime_utc": None}, {"issue_time": None}),
        ({"expires_datetime_utc": "expiry"}, {"expiry_time": "expiry"}),
    ],
)
def test_map_warning_list_existing_field_rules(fields, expected):
    warning = {"id": "synthetic", **fields}
    payload = {"warnings": [warning]}
    before = deepcopy(payload)

    result = map_warning_list(payload, timestamp=lambda: "fixed")

    assert result == {
        "metadata": {"response_timestamp": "fixed"},
        "data": [{**warning, **expected}],
    }
    assert payload == before
    assert result["data"][0] is not warning


def test_map_warning_list_empty_snapshot_uses_timestamp_once():
    calls = []

    def timestamp():
        calls.append(True)
        return "fixed"

    assert map_warning_list({"warnings": []}, timestamp=timestamp) == {
        "metadata": {"response_timestamp": "fixed"},
        "data": [],
    }
    assert calls == [True]
