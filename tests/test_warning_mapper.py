"""HA-independent characterization of V2 warning list validation and mapping."""

import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest

# Import the pure PyBoM module without loading the HA integration initializer.
PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_mapper import (
    details_match_revision,
    map_warning_list,
    valid_warning_list,
    warning_is_expired,
    warning_revision,
)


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
        (
            {"type": "WST"},
            {
                "type_code": "WST",
                "type": "severe_thunderstorm_warning",
                "short_title": "Severe Thunderstorm Warning",
                "icon": "mdi:weather-lightning",
            },
        ),
        (
            {"type": "STW"},
            {
                "type_code": "STW",
                "type": "severe_thunderstorm_warning",
                "short_title": "Severe Thunderstorm Warning",
                "icon": "mdi:weather-lightning",
            },
        ),
        (
            {"type": "WSW"},
            {
                "type_code": "WSW",
                "type": "severe_weather_warning",
                "short_title": "Severe Weather Warning",
                "icon": "mdi:weather-cloudy-alert",
            },
        ),
        (
            {"type": "SWW"},
            {
                "type_code": "SWW",
                "type": "severe_weather_warning",
                "short_title": "Severe Weather Warning",
                "icon": "mdi:weather-cloudy-alert",
            },
        ),
        (
            {"type": "WFL"},
            {
                "type_code": "WFL",
                "type": "flood_warning",
                "short_title": "Flood Warning",
                "icon": "mdi:home-flood",
            },
        ),
        (
            {"type": "WMS"},
            {
                "type_code": "WMS",
                "type": "marine_wind_warning",
                "short_title": "Marine Wind Warning",
                "icon": "mdi:weather-windy",
            },
        ),
        (
            {"type": "WHW"},
            {
                "type_code": "WHW",
                "type": "heatwave_warning",
                "short_title": "Heatwave Warning",
                "icon": "mdi:thermometer-high",
            },
        ),
        (
            {"type": "WOW"},
            {
                "type_code": "WOW",
                "type": "ocean_wind_warning",
                "short_title": "Ocean Wind Warning",
                "icon": "mdi:weather-windy",
            },
        ),
        (
            {"type": "WFW"},
            {
                "type_code": "WFW",
                "type": "fire_weather_warning",
                "short_title": "Fire Weather Warning",
                "icon": "mdi:fire-alert",
            },
        ),
        (
            {"type": "WSG"},
            {
                "type_code": "WSG",
                "type": "sheep_graziers_warning",
                "short_title": "Sheep Graziers Warning",
                "icon": "mdi:sheep",
            },
        ),
        ({"type": "UNKNOWN"}, {"type": "UNKNOWN", "type_code": "UNKNOWN"}),
        (
            {"type": "flood_watch"},
            {"short_title": "Flood Watch", "icon": "mdi:water-alert"},
        ),
        (
            {"type": "hazardous_surf_warning"},
            {"short_title": "Hazardous Surf Warning", "icon": "mdi:waves"},
        ),
        ({"type": "wfl"}, {"type": "wfl", "type_code": "wfl"}),
        ({"type": ""}, {"type": ""}),
        ({"type": 123}, {"type": 123}),
        ({"issue_type": "Alert"}, {"phase": "alert"}),
        ({"issue_type": "Final"}, {"phase": "final"}),
        ({"issue_type": "Cancellation"}, {"phase": "cancelled"}),
        ({"issue_type": "Update", "severity_code": "CAN"}, {"phase": "cancelled"}),
        ({"severity_code": ["STD", "CAN"]}, {}),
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

    expected_warning = {"icon": "mdi:alert", **warning, **expected}
    assert result == {
        "metadata": {"response_timestamp": "fixed"},
        "data": [
            {key: value for key, value in expected_warning.items() if value is not None}
        ],
    }
    assert payload == before
    assert result["data"][0] is not warning


@pytest.mark.parametrize(
    "raw_type",
    [None, "", "   ", 123, "severe_thunderstorm_warning", "flood_watch"],
)
def test_map_warning_list_does_not_invent_type_code(raw_type):
    source = {"id": "synthetic", "type": raw_type}
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    assert "type_code" not in result["data"][0]
    assert source["type"] == raw_type


def test_map_warning_list_normalises_storm_display_fields():
    area = (
        "<p>parts of Darling Downs and Granite Belt and Southeast Coast Forecast "
        "Districts.</p>\n\n<p></p>"
    )
    source = {
        "id": "IDQ21033",
        "type": "WST",
        "title": "<p>Severe Thunderstorm Warning</p> <p>for HEAVY RAINFALL</p>",
        "sub_title": area,
        "area_summary": [area],
        "phenomena_summary": "<p>for HEAVY RAINFALL</p>",
        "issue_type": "Alert",
        "severity_code": ["STD"],
        "issue_datetime_utc": "2026-12-12T12:16:10Z",
        "expires_datetime_utc": "2026-12-12T17:16:03Z",
    }
    before = deepcopy(source)
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    plain_area = (
        "parts of Darling Downs and Granite Belt and Southeast Coast Forecast "
        "Districts."
    )
    assert result["data"] == [
        {
            **source,
            "type": "severe_thunderstorm_warning",
            "type_code": "WST",
            "short_title": "Severe Thunderstorm Warning",
            "icon": "mdi:weather-lightning",
            "warning_url": (
                "https://www.bom.gov.au/warning/severe-thunderstorm-warning/IDQ21033"
            ),
            "title": "Severe Thunderstorm Warning for HEAVY RAINFALL",
            "sub_title": plain_area,
            "area_summary": [plain_area],
            "phenomena_summary": "for HEAVY RAINFALL",
            "issue_time": source["issue_datetime_utc"],
            "expiry_time": source["expires_datetime_utc"],
            "phase": "alert",
        }
    ]
    assert source == before
    assert result["data"][0]["area_summary"] is not source["area_summary"]


@pytest.mark.parametrize(
    "key", ["title", "sub_title", "area_summary", "phenomena_summary"]
)
@pytest.mark.parametrize(
    "value", [None, "", " \n\t", "<p></p>", "<script>hidden</script>", 0, False]
)
def test_map_warning_list_omits_unusable_display_fields(key, value):
    result = map_warning_list(
        {"warnings": [{"id": "synthetic", key: value}]}, timestamp=lambda: "fixed"
    )
    assert result["data"] == [{"id": "synthetic", "icon": "mdi:alert"}]


@pytest.mark.parametrize("key", ["area_summary", "phenomena_summary"])
def test_map_warning_list_keeps_summary_list_shape_order_and_structure(key):
    value = [
        "<p>First &amp; second</p>",
        None,
        "<p></p>",
        "<ul><li>Area<ol><li>Subarea</li></ol></li></ul>",
        "First & second",
        42,
    ]
    source = {"id": "synthetic", key: value}
    before = deepcopy(source)
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    assert result["data"][0][key] == [
        "First & second",
        "• Area\n    1. Subarea",
        "First & second",
    ]
    assert source == before


@pytest.mark.parametrize("key", ["area_summary", "phenomena_summary"])
@pytest.mark.parametrize("value", [[], [None, "<p></p>", " "]])
def test_map_warning_list_omits_empty_summary_lists(key, value):
    result = map_warning_list(
        {"warnings": [{"id": "synthetic", key: value}]}, timestamp=lambda: "fixed"
    )
    assert result["data"] == [{"id": "synthetic", "icon": "mdi:alert"}]


def test_map_warning_list_preserves_plain_heatwave_and_unknown_fields():
    source = {
        "id": "IDQ21013",
        "type": "WHW",
        "title": "Heatwave warning",
        "sub_title": "Queensland",
        "area_summary": "Peninsula\n\n- Coast\n    - District",
        "phenomena_summary": "<p>Severe heatwave</p>",
        "custom": {"text": "<p>Unmapped source text</p>", "none": None},
        "other": False,
        "zero": 0,
    }
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    assert result["data"] == [
        {
            **source,
            "type": "heatwave_warning",
            "type_code": "WHW",
            "short_title": "Heatwave Warning",
            "icon": "mdi:thermometer-high",
            "area_summary": "Peninsula\n- Coast\n    - District",
            "phenomena_summary": "Severe heatwave",
        }
    ]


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


ISSUE = "2026-01-01T00:00:00Z"
PRODUCT = "IDQ00000"
REVISION = (PRODUCT, datetime(2026, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize(
    "issue",
    [ISSUE, "2026-01-01T00:00:00+00:00", "2026-01-01T10:00:00+10:00"],
)
def test_revision_normalizes_instants_without_mutating_source(issue):
    source = {"id": PRODUCT, "issue_time": issue, "issue_datetime_utc": ISSUE}
    before = deepcopy(source)
    assert warning_revision(source) == REVISION
    assert source == before


@pytest.mark.parametrize(
    "product_id",
    [
        None,
        1,
        "",
        "IDQ0000",
        "idq00000",
        " IDQ00000",
        "IDQ00000/",
        "IDQ１２３４５",
    ],
)
def test_revision_rejects_unsupported_product_ids(product_id):
    assert warning_revision({"id": product_id, "issue_time": ISSUE}) is None


@pytest.mark.parametrize(
    "issue",
    [
        None,
        42,
        "",
        "bad",
        "2026-01-01",
        "2026-01-01T00:00:00",
        "0001-01-01T00:00:00+01:00",
    ],
)
def test_revision_rejects_invalid_or_naive_time(issue):
    assert warning_revision({"id": PRODUCT, "issue_time": issue}) is None


def test_revision_requires_consistent_source_and_mapped_issue_times():
    assert warning_revision({"id": PRODUCT, "issue_datetime_utc": ISSUE}) == REVISION
    assert warning_revision({"id": PRODUCT, "issue_time": ISSUE}) == REVISION
    assert warning_revision({"id": PRODUCT}) is None
    assert warning_revision(None) is None
    inconsistent = {
        "id": PRODUCT,
        "issue_time": ISSUE,
        "issue_datetime_utc": "2026-01-01T00:00:01Z",
    }
    assert warning_revision(inconsistent) is None


def detail_envelope():
    return {
        "ref": {"product": {"number": PRODUCT}},
        "meta": {"issue_datetime_utc": "2026-01-01T10:00:00+10:00"},
        "warning": {
            "id": PRODUCT,
            "onset_datetime_utc": "2025-12-31T23:59:53Z",
        },
    }


def test_details_match_metadata_issue_not_onset():
    assert details_match_revision(detail_envelope(), REVISION)


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        (("ref",), None),
        (("ref", "product"), []),
        (("ref", "product", "number"), "IDQ00001"),
        (("ref", "product", "number"), None),
        (("meta",), None),
        (("meta", "issue_datetime_utc"), None),
        (("meta", "issue_datetime_utc"), "2026-01-01T00:00:01Z"),
        (("meta", "issue_datetime_utc"), "2025-12-31T23:59:59Z"),
        (("meta", "issue_datetime_utc"), "2026-01-01T00:00:00"),
        (("warning",), []),
        (("warning", "id"), "IDQ00001"),
        (("warning", "id"), None),
    ],
)
def test_details_reject_mismatched_or_malformed_identity(path, replacement):
    payload = detail_envelope()
    parent = payload
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = replacement
    assert not details_match_revision(payload, REVISION)


@pytest.mark.parametrize("payload", [None, [], {}, "text"])
def test_details_reject_missing_envelope(payload):
    assert not details_match_revision(payload, REVISION)


@pytest.mark.parametrize(
    ("expiry", "expected"),
    [
        (ISSUE, True),
        ("2026-01-01T10:00:00+10:00", True),
        ("2025-12-31T23:59:59Z", True),
        ("2026-01-01T00:00:01Z", False),
        (None, False),
        (42, False),
        ("bad", False),
        ("2025-12-31T00:00:00", False),
    ],
)
def test_expiry_is_only_a_valid_offset_aware_instant(expiry, expected):
    now = REVISION[1].timestamp()
    assert warning_is_expired({"expiry_time": expiry}, now) is expected


def test_map_warning_list_omits_only_top_level_nulls():
    warning = {
        "id": "IDQ00000",
        "type": "WHW",
        "area_summary": None,
        "phenomena_summary": None,
        "issue_datetime_utc": "2026-01-01T00:00:00Z",
        "expires_datetime_utc": None,
        "severity_code": ["SEV"],
        "zero": 0,
        "flag": False,
        "empty_text": "",
        "empty_list": [],
        "empty_object": {},
        "nested": {"source": None},
    }
    before = deepcopy(warning)
    result = map_warning_list({"warnings": [warning]}, timestamp=lambda: "fixed")
    assert result["data"] == [
        {
            "id": "IDQ00000",
            "type": "heatwave_warning",
            "type_code": "WHW",
            "short_title": "Heatwave Warning",
            "icon": "mdi:thermometer-high",
            "issue_datetime_utc": "2026-01-01T00:00:00Z",
            "issue_time": "2026-01-01T00:00:00Z",
            "severity_code": ["SEV"],
            "zero": 0,
            "flag": False,
            "empty_text": "",
            "empty_list": [],
            "empty_object": {},
            "nested": {"source": None},
        }
    ]
    assert warning == before


@pytest.mark.parametrize(
    ("code", "product_id", "slug"),
    [
        ("WST", "IDQ00000", "severe-thunderstorm-warning"),
        ("STW", "IDQ00000", "severe-thunderstorm-warning"),
        ("WMS", "IDQ00000", "marine-wind-warning"),
        ("WST", "IDQ00000/other", None),
        ("WMS", "idq00000", None),
        ("WHW", "IDQ00000", None),
        ("WFL", "IDQ00000", None),
        ("UNKNOWN", "IDQ00000", None),
    ],
)
def test_public_warning_urls_only_use_verified_routes(code, product_id, slug):
    result = map_warning_list(
        {"warnings": [{"type": code, "id": product_id}]}, timestamp=lambda: "fixed"
    )["data"][0]
    if slug:
        assert result["warning_url"] == (
            f"https://www.bom.gov.au/warning/{slug}/{product_id}"
        )
    else:
        assert "warning_url" not in result
    assert "warning_number" not in result


def test_explicit_short_title_is_preserved_and_cleaned():
    result = map_warning_list(
        {
            "warnings": [
                {
                    "type": "WFL",
                    "id": "IDQ00000",
                    "short_title": "<p>Flood bulletin</p>",
                }
            ]
        },
        timestamp=lambda: "fixed",
    )
    assert result["data"][0]["short_title"] == "Flood bulletin"


@pytest.mark.parametrize(
    ("warning_type", "icon"),
    [
        ("severe_thunderstorm_warning", "mdi:weather-lightning"),
        ("severe_weather_warning", "mdi:weather-cloudy-alert"),
        ("flood_warning", "mdi:home-flood"),
        ("heatwave_warning", "mdi:thermometer-high"),
        ("marine_wind_warning", "mdi:weather-windy"),
        ("ocean_wind_warning", "mdi:weather-windy"),
        ("fire_weather_warning", "mdi:fire-alert"),
        ("sheep_graziers_warning", "mdi:sheep"),
        (None, "mdi:alert"),
        ([], "mdi:alert"),
        ({}, "mdi:alert"),
        ("UNKNOWN", "mdi:alert"),
    ],
)
def test_warning_icon_for_canonical_and_unrecognised_types(warning_type, icon):
    source = {"id": "synthetic", "type": warning_type, "icon": "source"}
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    assert result["data"][0]["icon"] == icon
    assert source["icon"] == "source"


@pytest.mark.parametrize(
    ("code", "mapped_type", "title", "icon"),
    [
        (
            "WBU",
            "bushwalkers_weather_alert",
            "Bushwalkers Weather Alert",
            "mdi:hiking",
        ),
        (
            "WCH",
            "coastal_hazard_warning",
            "Coastal Hazard Warning",
            "mdi:waves",
        ),
        (
            "WFW",
            "fire_weather_warning",
            "Fire Weather Warning",
            "mdi:fire-alert",
        ),
        (
            "WFL",
            "flood_warning",
            "Flood Warning",
            "mdi:home-flood",
        ),
        (
            "WFT",
            "flood_watch",
            "Flood Watch",
            "mdi:water-alert",
        ),
        (
            "WFR",
            "frost_warning",
            "Frost Warning",
            "mdi:snowflake-alert",
        ),
        (
            "WHS",
            "hazardous_surf_warning",
            "Hazardous Surf Warning",
            "mdi:waves",
        ),
        (
            "WHW",
            "heatwave_warning",
            "Heatwave Warning",
            "mdi:thermometer-high",
        ),
        (
            "WMS",
            "marine_wind_warning",
            "Marine Wind Warning",
            "mdi:weather-windy",
        ),
        (
            "WOW",
            "ocean_wind_warning",
            "Ocean Wind Warning",
            "mdi:weather-windy",
        ),
        (
            "WRW",
            "road_weather_alert",
            "Road Weather Alert",
            "mdi:road-variant",
        ),
        (
            "WST",
            "severe_thunderstorm_warning",
            "Severe Thunderstorm Warning",
            "mdi:weather-lightning",
        ),
        (
            "WSW",
            "severe_weather_warning",
            "Severe Weather Warning",
            "mdi:weather-cloudy-alert",
        ),
        (
            "WSG",
            "sheep_graziers_warning",
            "Sheep Graziers Warning",
            "mdi:sheep",
        ),
        (
            "WTC",
            "tropical_cyclone_warning",
            "Tropical Cyclone Watch/Warning",
            "mdi:weather-hurricane",
        ),
        (
            "WTW",
            "tsunami_warning",
            "Tsunami Warning",
            "mdi:tsunami",
        ),
    ],
)
def test_extended_warning_taxonomy(code, mapped_type, title, icon):
    source = {"id": "synthetic", "type": code, "severity_code": ["FUTURE", "CAN"]}
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    expected = {
        **source,
        "type": mapped_type,
        "type_code": code,
        "short_title": title,
        "icon": icon,
    }
    assert result["data"] == [expected]
    source["type"] = mapped_type
    # A pre-normalised input has no source BoM code to carry through.
    assert map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")[
        "data"
    ] == [{key: value for key, value in expected.items() if key != "type_code"}]


@pytest.mark.parametrize(
    ("issue_type", "severity", "phase"),
    [
        ("Alert", ["CAN", "SEV"], "alert"),
        ("Update", ["STR", "CAN", "GALE"], "update"),
        ("Cancel", ["CAN", "SEV"], "cancelled"),
        ("Update", ["CAN"], "cancelled"),
        ("Update", ["BLWMIN"], "update"),
        ("Final", ["MIN"], "final"),
    ],
)
def test_warning_phase_with_multiple_severities(issue_type, severity, phase):
    source = {"id": "synthetic", "issue_type": issue_type, "severity_code": severity}
    result = map_warning_list({"warnings": [source]}, timestamp=lambda: "fixed")
    assert result["data"] == [{**source, "phase": phase, "icon": "mdi:alert"}]
