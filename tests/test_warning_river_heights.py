"""Offline tests for source-associated structured flood observations."""

import sys
from copy import deepcopy
from pathlib import Path

import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_parser import parse_warning_details
from PyBoM.warning_river_heights import parse_river_heights


def section(height="1.40", name="Example River Gauge", **fields):
    return {
        "type": "WFL",
        "is_hazard": "false",
        "area": [
            {
                "geocode": [
                    {"type": "aac:river_basin", "name": "Basin"},
                    {"type": "aac:river_obs_site", "code": "QLD_RO0001", "name": name},
                ]
            }
        ],
        "river_site_obs": [{"height_m": height, **fields}],
    }


def payload(*sections, code="WFL"):
    return {"ref": {"type": code}, "meta": {}, "warning": {"info": list(sections)}}


def test_river_heights_preserve_order_values_and_source_times():
    source = payload(
        section(
            height_change_tendency=" Steady ",
            height_obs_datetime_utc="2026-12-08T23:00:00Z",
        ),
        section(-0.2, "Other Gauge", height_change_tendency="falling"),
        section(0, "Zero Gauge", height_obs_datetime_utc="2026-12-08T23:00:00"),
    )
    original = deepcopy(source)
    expected = [
        {
            "location": "Example River Gauge",
            "height": 1.4,
            "unit": "m",
            "tendency": "steady",
            "observation_time": "2026-12-08T23:00:00Z",
        },
        {"location": "Other Gauge", "height": -0.2, "unit": "m", "tendency": "falling"},
        {"location": "Zero Gauge", "height": 0.0, "unit": "m"},
    ]
    assert parse_river_heights(source) == expected
    assert parse_warning_details(source) == {"river_heights": expected}
    assert source == original


@pytest.mark.parametrize(
    "height",
    [
        None,
        True,
        False,
        "",
        "NaN",
        "Infinity",
        "-inf",
        float("nan"),
        float("inf"),
        [],
        {},
        "not numeric",
        10**400,
        "1_000",
    ],
)
def test_invalid_height_does_not_publish_observation(height):
    assert parse_river_heights(payload(section(height))) == []


@pytest.mark.parametrize(
    "name", [None, False, "", "   ", "<p>Gauge</p>", "&lt;p&gt;Gauge&lt;/p&gt;"]
)
def test_invalid_site_name_is_omitted(name):
    assert parse_river_heights(payload(section(name=name))) == []


def test_ambiguous_sites_and_measurements_are_not_guessed():
    multiple_sites = section()
    multiple_sites["area"][0]["geocode"].append(
        {"type": "aac:river_obs_site", "name": "Another Gauge"}
    )
    multiple_rows = section()
    multiple_rows["river_site_obs"].append({"height_m": 2})
    no_site = section()
    no_site["area"][0]["geocode"] = [
        {"type": "aac:river_fcst_site", "name": "Forecast Gauge"}
    ]
    malformed_area = section()
    malformed_area["area"].append(None)
    source = payload(multiple_sites, multiple_rows, no_site, malformed_area)
    assert parse_river_heights(source) == []


@pytest.mark.parametrize("code", ["WMS", "WHW", "WST", None])
def test_non_flood_response_is_not_interpreted_as_river_observations(code):
    assert parse_river_heights(payload(section(), code=code)) == []


def test_non_flood_section_and_unknown_optional_values_are_ignored():
    wrong_type = section()
    wrong_type["type"] = "WMS"
    valid = section(height_change_tendency="unknown", height_obs_datetime_utc="invalid")
    assert parse_river_heights(payload(wrong_type, valid)) == [
        {"location": "Example River Gauge", "height": 1.4, "unit": "m"}
    ]


@pytest.mark.parametrize(
    "source",
    [
        None,
        [],
        {},
        {"ref": {"type": "WFL"}},
        {"ref": {"type": "WFL"}, "warning": {"info": None}},
    ],
)
def test_invalid_envelopes_are_safe(source):
    assert parse_river_heights(source) == []
