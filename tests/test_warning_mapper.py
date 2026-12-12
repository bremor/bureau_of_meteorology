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
        "data": [
            {
                key: value
                for key, value in {**warning, **expected}.items()
                if value is not None
            }
        ],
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
