"""Regression tests for CAP transformation of the existing warning payload."""

from datetime import UTC, datetime

from custom_components.bureau_of_meteorology.cap_warnings import (
    active_warnings,
    cap_attributes,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def test_heatwave_fixture():
    original = {
        "id": "IDV21013",
        "phase": "alert",
        "severity_code": ["SEV"],
        "type": "heatwave_warning",
        "title": "Heatwave warning",
        "sub_title": "Victoria",
        "expires_datetime_utc": "2026-12-21T09:44:18Z",
    }
    warnings = active_warnings([original], NOW)
    assert warnings[0]["rank"] == 3
    assert "rank" not in original
    attrs = cap_attributes(warnings)
    assert attrs["warning_count"] == 1
    assert attrs["awareness_type"] == "5; high-temperature"
    assert attrs["awareness_level"] == "3; orange; Severe"
    assert attrs["event"] == "Heatwave warning"
    assert attrs["headline"] == "Victoria"


def test_empty_and_expired():
    assert cap_attributes(active_warnings([], NOW))["warning_count"] == 0
    assert (
        active_warnings(
            [{"phase": "alert", "expiry_time": "2026-12-19T00:00:00Z"}], NOW
        )
        == []
    )
    assert active_warnings([{"phase": "cancelled"}], NOW) == []


def test_multiple_sorted_and_stable():
    warnings = [
        {"id": "b", "phase": "alert", "severity_code": ["MOD"]},
        {"id": "a", "phase": "update", "severity_code": ["SEV"]},
    ]
    result = active_warnings(warnings, NOW)
    assert [item["id"] for item in result] == ["a", "b"]
    assert [item["rank"] for item in result] == [3, 2]
