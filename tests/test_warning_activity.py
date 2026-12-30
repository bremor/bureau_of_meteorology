"""HA-independent activity policy for the shared warning snapshot."""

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
from PyBoM.warning_mapper import map_warning_list

NOW = datetime(2026, 12, 27, 5, tzinfo=UTC).timestamp()


@pytest.mark.parametrize(
    ("fields", "active"),
    [
        ({}, True),
        ({"phase": "final", "severity_code": ["BLWMIN"]}, True),
        ({"phase": "unknown", "severity_code": ["FUTURE_CODE"]}, True),
        ({"severity_code": "CAN"}, False),
        ({"severity_code": ["CAN", "CAN"]}, False),
        ({"severity_code": ["CAN", "STR"]}, True),
        ({"severity_code": ["CAN", None]}, True),
        ({"severity_code": [], "phase": "update"}, True),
        ({"issue_type": "Cancel"}, False),
        ({"phase": "cancelled"}, False),
        ({"issue_type": "Cancel", "severity_code": ["CAN", "GALE"]}, True),
        ({"phase": "cancelled", "severity_code": ["FUTURE_CODE"]}, True),
        ({"issue_type": "Cancel", "severity_code": [None, 3]}, False),
        ({"severity_code": {"code": "CAN"}}, True),
        ({"title": "Cancellation of synthetic warning"}, True),
        ({"onset": "2026-12-28T00:00:00Z"}, True),
        ({"expiry_time": "2026-12-27T05:00:01Z"}, True),
        ({"expiry_time": "2026-12-27T05:00:00Z"}, False),
        ({"expires_datetime_utc": "2026-12-27T15:00:00+10:00"}, False),
        ({"expiry_time": "2026-12-27T04:59:59Z"}, False),
        ({"expiry_time": "2026-12-27T04:59:59"}, True),
        ({"expiry_time": "invalid"}, True),
        ({"expiry_time": 0}, True),
        ({"expiry_time": None}, True),
        (
            {
                "expiry_time": "2026-12-27T04:59:59Z",
                "issue_type": "Cancel",
                "severity_code": ["CAN", "STR"],
            },
            False,
        ),
    ],
)
def test_activity_policy(fields, active):
    warning = {"id": "synthetic-1", **fields}
    assert active_warnings([warning], NOW) == ([warning] if active else [])


@pytest.mark.parametrize("warnings", [None, {}, "invalid", [None], [{}], [{"id": " "}]])
def test_invalid_snapshot_is_not_clear(warnings):
    assert active_warnings(warnings, NOW) is None


def test_valid_empty_snapshot_is_clear():
    assert active_warnings([], NOW) == []


def test_source_order_duplicates_and_original_records_are_preserved():
    warnings = [
        {"id": "same", "severity_code": ["CAN", "GALE"]},
        {"id": "cancelled", "severity_code": ["CAN"]},
        {"id": "same", "phase": "final"},
    ]
    original = deepcopy(warnings)
    assert active_warnings(warnings, NOW) == [warnings[0], warnings[2]]
    assert warnings == original


def test_normalised_cancel_phase_does_not_hide_mixed_hazards():
    mapped = map_warning_list(
        {
            "warnings": [
                {
                    "id": "synthetic-1",
                    "issue_type": "Cancel",
                    "severity_code": ["CAN", "SEV"],
                }
            ]
        },
        timestamp=lambda: "2026-12-27T05:00:00Z",
    )
    assert mapped["data"][0]["phase"] == "cancelled"
    assert active_warnings(mapped["data"], NOW) == mapped["data"]
