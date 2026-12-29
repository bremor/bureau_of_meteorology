"""Offline Synthetic-CAP contract, mapping and snapshot regression tests."""

import json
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

from PyBoM.warning_activity import active_warnings
from PyBoM.warning_cap import (
    map_warning_to_cap,
    map_warnings_to_cap,
    representative_alert_attributes,
)
from PyBoM.warning_mapper import map_warning_list


@pytest.mark.parametrize(
    ("family", "code", "expected"),
    [
        ("WBU", "STD", "Moderate"),
        ("WFW", "HIGH", "Moderate"),
        ("WFW", "EXT", "Severe"),
        ("WFW", "CAT", "Extreme"),
        ("WFL", "MIN", "Minor"),
        ("WFL", "MOD", "Moderate"),
        ("WFL", "MAJ", "Severe"),
        ("WFT", "MIN", "Minor"),
        ("WFT", "MOD", "Moderate"),
        ("WFT", "MINMOD", "Moderate"),
        ("WFT", "MAJ", "Severe"),
        ("WFT", "MINMAJ", "Severe"),
        ("WFT", "MODMAJ", "Severe"),
        ("WFR", "STD", "Moderate"),
        ("WFR", "SEV", "Severe"),
        ("WHS", "STD", "Moderate"),
        ("WMS", "SMCRFT", "Moderate"),
        ("WMS", "STR", "Moderate"),
        ("WMS", "GALE", "Moderate"),
        ("WMS", "STO", "Severe"),
        ("WMS", "HURR", "Extreme"),
        ("WRW", "STD", "Moderate"),
        ("WSG", "STD", "Moderate"),
        ("WSG", "SEV", "Severe"),
        ("WTC", "TCLOW", "Moderate"),
        ("WTC", "TCCAT1", "Moderate"),
        ("WTC", "TCCAT2", "Severe"),
        ("WTC", "TCCAT3", "Severe"),
        ("WTC", "TCCAT4", "Extreme"),
        ("WTC", "TCCAT5", "Extreme"),
        ("WST", "STD", "Unknown"),
        ("STW", "STD", "Unknown"),
        ("WSW", "STD", "Unknown"),
        ("SWW", "STD", "Unknown"),
        ("WCH", "STD", "Unknown"),
        ("WFL", "BLWMIN", "Unknown"),
        ("WFL", "UNCL", "Unknown"),
        ("WOW", "SECURITE", "Unknown"),
        ("WHW", "EXT", "Unknown"),
        ("WTW", "WARN", "Unknown"),
        ("WMS", "EXT", "Unknown"),
        ("WFL", "CAN", "Unknown"),
        ("FUTURE", "MAJ", "Unknown"),
    ],
)
def test_family_specific_severity(family, code, expected):
    alert = map_warning_to_cap(
        {"type_code": family, "severity_code": [code], "area_state_code": "NSW"}
    )
    assert alert["severity"] == expected
    levels = {
        "Minor": "2; yellow; Moderate",
        "Moderate": "2; yellow; Moderate",
        "Severe": "3; orange; Severe",
        "Extreme": "4; red; Extreme",
    }
    assert alert.get("awareness_level") == levels.get(expected)
    assert alert["urgency"] == alert["certainty"] == "Unknown"


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        ("STR", "Moderate"),
        (["str", " GALE ", "CAN"], "Moderate"),
        (["STR", "STO"], "Unknown"),
        (["STR", "FUTURE"], "Unknown"),
        (["STR", None], "Unknown"),
        (["STR", 0], "Unknown"),
        (["STR", ""], "Unknown"),
        (["CAN", "CAN"], "Unknown"),
        ([], "Unknown"),
        ({"code": "STR"}, "Unknown"),
        (None, "Unknown"),
    ],
)
def test_mixed_or_malformed_severity(codes, expected):
    alert = map_warning_to_cap({"type_code": "WMS", "severity_code": codes})
    assert alert["severity"] == expected


@pytest.mark.parametrize("state", [None, "QLD", "VIC", 12, []])
def test_flood_watch_outside_nsw(state):
    alert = map_warning_to_cap(
        {"type_code": "WFT", "severity_code": "MAJ", "area_state_code": state}
    )
    assert alert["severity"] == "Unknown"
    assert "awareness_level" not in alert


@pytest.mark.parametrize(
    "fields", [{"phase": "FIN"}, {"phase": "final"}, {"title": "Final Flood Warning"}]
)
def test_final_flood_has_unknown_severity(fields):
    alert = map_warning_to_cap({"type_code": "WFL", "severity_code": "MAJ", **fields})
    assert alert["severity"] == "Unknown"


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"short_title": "Flood Warning", "title": "Major Flood Warning"},
            "Flood Warning",
        ),
        ({"short_title": "  Marine Wind Warning  "}, "Marine Wind Warning"),
        ({"title": "Severe Thunderstorm Warning"}, "Severe Thunderstorm Warning"),
        ({"short_title": " ", "title": "Future warning type"}, "Future warning type"),
        (
            {"short_title": None, "title": "Unknown warning family"},
            "Unknown warning family",
        ),
        ({"short_title": ["invalid"], "title": "Valid title"}, "Valid title"),
        ({"short_title": 12, "title": 42}, None),
        ({"title": " "}, None),
        ({"type_code": "WFL"}, None),
        ({}, None),
    ],
)
def test_event_uses_source_titles(fields, expected):
    alert = map_warning_to_cap(fields)
    if expected is None:
        assert "event" not in alert
    else:
        assert alert["event"] == expected
    assert "awareness_type" not in alert
    assert "awareness_level" not in alert


@pytest.mark.parametrize(
    ("family", "expected"),
    [
        ("WFL", "Flood Warning"),
        ("WFT", "Flood Watch"),
        ("WST", "Severe Thunderstorm Warning"),
        ("STW", "Severe Thunderstorm Warning"),
        ("WHW", "Heatwave Warning"),
        ("WFR", "Frost Warning"),
        ("WCH", "Coastal Hazard Warning"),
        ("WHS", "Hazardous Surf Warning"),
        ("WMS", "Marine Wind Warning"),
        ("WOW", "Ocean Wind Warning"),
        ("WFW", "Fire Weather Warning"),
        ("WTC", "Tropical Cyclone Watch/Warning"),
        ("WSW", "Severe Weather Warning"),
        ("SWW", "Severe Weather Warning"),
        ("WTW", "Tsunami Warning"),
        ("WBU", "Bushwalkers Weather Alert"),
        ("WRW", "Road Weather Alert"),
        ("WSG", "Sheep Graziers Warning"),
        ("FUTURE", "Synthetic bulletin"),
    ],
)
def test_event_reuses_normalised_warning_type(family, expected):
    warning = map_warning_list(
        {
            "warnings": [
                {"id": "IDQ20850", "type": family, "title": "Synthetic bulletin"}
            ]
        },
        timestamp=lambda: "2026-12-27T05:00:00Z",
    )["data"][0]
    alert = map_warning_to_cap(warning)
    assert alert["event"] == expected
    assert alert["headline"] == "Synthetic bulletin"
    assert alert["eventCode"] == [{"valueName": "BOM:TypeCode", "value": family}]
    assert "awareness_type" not in alert
    assert "awareness_level" not in alert


def test_does_not_reverse_map_missing_raw_type():
    alert = map_warning_to_cap({"type": "flood_warning", "severity_code": "MAJ"})
    assert alert["severity"] == "Unknown"
    assert "awareness_type" not in alert


@pytest.mark.parametrize(
    "issue",
    [
        None,
        42,
        "bad",
        "2026-12-27T05:00:00",
        "2026-12-27T05:00:00.1234567Z",
        "2026-12-27T05:00:00+00:99",
        "0001-01-01T00:00:00+10:00",
    ],
)
def test_invalid_or_unsupported_issue_time(issue):
    alert = map_warning_to_cap({"id": "IDQ20850", "issue_time": issue})
    assert "identifier" not in alert
    assert "sent" not in alert


def test_revision_identity_and_timestamp_precision():
    first = map_warning_to_cap(
        {"id": "IDQ20850", "issue_time": "2026-12-27T05:00:00.123456Z"}
    )
    equivalent = map_warning_to_cap(
        {"id": "IDQ20850", "issue_time": "2026-12-27T15:00:00.123456+10:00"}
    )
    changed = map_warning_to_cap(
        {"id": "IDQ20850", "issue_time": "2026-12-27T05:00:00.123457Z"}
    )
    assert first["identifier"] == equivalent["identifier"]
    assert first["identifier"] != changed["identifier"]
    assert first["identifier"] == (
        "synthetic-bom:IDQ20850:2026-12-27T05:00:00.123456+00:00"
    )


def test_timestamp_conflict_and_unknown_product_identity():
    alert = map_warning_to_cap(
        {
            "id": "IDQ20850",
            "issue_time": "2026-12-27T05:00:00Z",
            "issue_datetime_utc": "2026-12-27T06:00:00Z",
            "expiry_time": "2026-12-28T05:00:00Z",
            "expires_datetime_utc": "2026-12-28T06:00:00Z",
        }
    )
    assert not {"identifier", "sent", "expires"} & alert.keys()
    alert = map_warning_to_cap({"id": "custom", "issue_time": "2026-12-27T05:00:00Z"})
    assert "sent" in alert
    assert "identifier" not in alert
    assert alert["parameter"] == [{"valueName": "BOM:ProductID", "value": "custom"}]


@pytest.mark.parametrize(
    ("issue", "phase", "expected"),
    [
        ("Alert", "new", "Alert"),
        ("Update", "update", "Update"),
        ("Cancel", "cancelled", None),
        ("Alert", "cancelled", None),
        ("unknown", "update", None),
        (None, "new", None),
    ],
)
def test_message_type_is_conservative(issue, phase, expected):
    alert = map_warning_to_cap({"issue_type": issue, "phase": phase})
    assert alert.get("msgType") == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://www.bom.gov.au/warning/marine-wind-warning/IDQ20850",
        "https://evil.test/warning/marine-wind-warning/IDQ20850",
        "https://www.bom.gov.au/warning/marine-wind-warning/IDQ20851",
        "https://www.bom.gov.au/warning/marine-wind-warning/IDQ20850?x=1",
        10,
    ],
)
def test_unverified_url_is_omitted(url):
    assert "web" not in map_warning_to_cap({"id": "IDQ20850", "warning_url": url})


def test_normalised_enriched_record_flat_contract_and_copy_boundary():
    warning = map_warning_list(
        {
            "warnings": [
                {
                    "id": "IDQ20850",
                    "type": "WMS",
                    "title": "Synthetic marine warning",
                    "severity_code": ["STR", "CAN", "GALE"],
                    "area_summary": ["Area A", "Area B"],
                    "issue_datetime_utc": "2026-12-27T05:00:00Z",
                    "expires_datetime_utc": "2026-12-28T05:00:00Z",
                    "issue_type": "Update",
                }
            ]
        },
        timestamp=lambda: "2026-12-27T05:00:00Z",
    )["data"][0]
    warning.update(
        summary="Summary",
        weather_situation="Summary",
        details=["Details", None, "More details"],
        safety_advice="Follow official advice.",
        next_issue="Tomorrow",
        images=[{"url": "local"}],
        river_heights=[{"height": 3}],
    )
    original = deepcopy(warning)
    alert = map_warning_to_cap(warning)
    assert alert["headline"] == "Synthetic marine warning"
    assert alert["eventCode"] == [{"valueName": "BOM:TypeCode", "value": "WMS"}]
    assert alert["severity"] == "Moderate"
    assert alert["event"] == "Marine Wind Warning"
    assert alert["awareness_level"] == "2; yellow; Moderate"
    assert alert["areaDesc"] == "Area A; Area B"
    assert alert["description"] == "Summary\n\nDetails\n\nMore details"
    assert alert["instruction"] == "Follow official advice."
    assert alert["expires"] == "2026-12-28T05:00:00+00:00"
    assert alert["web"] == warning["warning_url"]
    assert [
        p["value"] for p in alert["parameter"] if p["valueName"] == "BOM:SeverityCode"
    ] == ["STR", "CAN", "GALE"]
    assert (
        not {
            "awareness_type",
            "info",
            "sender",
            "status",
            "scope",
            "references",
            "images",
            "river_heights",
            "resource",
            "polygon",
            "onset",
            "effective",
            "category",
        }
        & alert.keys()
    )
    assert json.loads(json.dumps(alert, allow_nan=False)) == alert
    alert["parameter"][0]["value"] = "mutated"
    assert warning == original


def test_shared_snapshot_order_duplicates_and_missing_metadata():
    now = datetime(2026, 12, 27, 5, tzinfo=UTC).timestamp()
    warnings = [
        {"id": "same", "title": "First"},
        {"id": "cancelled", "severity_code": ["CAN"]},
        {"id": "same", "title": "Second"},
        {"id": "expired", "expiry_time": "2026-12-27T05:00:00Z"},
    ]
    active = active_warnings(warnings, now)
    assert active is not None
    alerts = map_warnings_to_cap(active)
    assert [alert["headline"] for alert in alerts] == ["First", "Second"]
    assert [alert["event"] for alert in alerts] == ["First", "Second"]
    assert all("identifier" not in alert for alert in alerts)
    assert map_warnings_to_cap([]) == []
    copies = map_warnings_to_cap([warnings[0], warnings[0]])
    copies[0]["parameter"][0]["value"] = "mutated"
    assert copies[1]["parameter"][0]["value"] == "same"


@pytest.mark.parametrize(
    ("severities", "selected"),
    [
        (["Minor", "Severe", "Extreme"], 2),
        (["Unknown", "Moderate", "Moderate"], 1),
        (["Unknown", "Unknown"], 0),
        (["Severe", "Unknown"], 0),
    ],
)
def test_representative_alert_severity_and_source_order(severities, selected):
    alerts = [
        {
            "severity": severity,
            "event": f"Warning {index}",
            "description": f"Warning {index} details",
        }
        for index, severity in enumerate(severities)
    ]
    original = deepcopy(alerts)
    attributes = representative_alert_attributes(alerts)
    assert attributes == {
        "synthetic": True,
        "warning_count": len(alerts),
        "event": f"Warning {selected}",
        "severity": severities[selected],
        "description": f"Warning {selected} details",
    }
    assert alerts == original


def test_representative_alert_flat_card_attributes():
    alert = map_warning_to_cap(
        {
            "type_code": "WFL",
            "severity_code": "MAJ",
            "short_title": "Flood Warning",
            "title": "Major flood warning",
            "expiry_time": "2026-12-28T05:00:00Z",
        }
    )
    assert representative_alert_attributes([alert]) == {
        "synthetic": True,
        "warning_count": 1,
        "event": "Flood Warning",
        "headline": "Major flood warning",
        "severity": "Severe",
        "expires": "2026-12-28T05:00:00+00:00",
        "awareness_level": "3; orange; Severe",
    }
    assert representative_alert_attributes([]) == {
        "synthetic": True,
        "warning_count": 0,
    }


def test_representative_alert_missing_title_and_unknown_severity():
    assert representative_alert_attributes([map_warning_to_cap({})]) == {
        "synthetic": True,
        "warning_count": 1,
        "severity": "Unknown",
    }


@pytest.mark.parametrize(
    ("enriched_fields", "expected"),
    [
        ({}, None),
        ({"summary": " ", "weather_situation": None, "details": []}, None),
        ({"weather_situation": "Weather situation"}, "Weather situation"),
        (
            {
                "summary": "Summary",
                "weather_situation": "Summary",
                "details": ["Details", "More details"],
            },
            "Summary\n\nDetails\n\nMore details",
        ),
    ],
)
def test_representative_alert_description(enriched_fields, expected):
    alerts = map_warnings_to_cap(
        [
            {
                "type_code": "WFL",
                "severity_code": "MIN",
                "title": "Minor flood warning",
                "weather_situation": "Other warning text",
            },
            {
                "type_code": "WFW",
                "severity_code": "CAT",
                "title": "Fire weather warning",
                **enriched_fields,
            },
        ]
    )
    attributes = representative_alert_attributes(alerts)
    assert attributes["event"] == "Fire weather warning"
    assert attributes["severity"] == "Extreme"
    if expected is None:
        assert "description" not in attributes
    else:
        assert attributes["description"] == expected == alerts[1]["description"]
