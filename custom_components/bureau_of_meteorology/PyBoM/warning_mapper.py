"""Validate and map coordinate warnings to the existing legacy envelope."""

from collections.abc import Callable
from typing import Any


def valid_warning_list(payload: Any) -> bool:
    """Check the existing coordinate warning list shape and identifiers."""
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("warnings"), list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and bool(item["id"].strip())
            for item in payload["warnings"]
        )
    )


def map_warning_list(
    warnings_payload: dict[str, Any], *, timestamp: Callable[[], str]
) -> dict[str, Any]:
    """Map an accepted warning list, preserving existing field and phase rules."""
    warning_types = {
        "WST": "severe_thunderstorm_warning",
        "STW": "severe_thunderstorm_warning",
        "WSW": "severe_weather_warning",
        "SWW": "severe_weather_warning",
        "WFL": "flood_warning",
        "WHW": "heatwave_warning",
        "WMS": "marine_wind_warning",
        "WOW": "ocean_wind_warning",
        "WFW": "fire_weather_warning",
        "WSG": "sheep_graziers_warning",
    }
    warnings = []
    for item in warnings_payload["warnings"]:
        warning = dict(item)
        warning_type = warning.get("type")
        if isinstance(warning_type, str):
            warning["type"] = warning_types.get(warning_type, warning_type)
        if "issue_datetime_utc" in warning:
            warning["issue_time"] = warning["issue_datetime_utc"]
        if "expires_datetime_utc" in warning:
            warning["expiry_time"] = warning["expires_datetime_utc"]
        issue_type = warning.get("issue_type")
        severity = warning.get("severity_code")
        if not isinstance(severity, (str, list)):
            severity = []
        if isinstance(issue_type, str) or "CAN" in severity:
            phase = issue_type.casefold() if isinstance(issue_type, str) else ""
            if phase.startswith("cancel") or "CAN" in severity:
                phase = "cancelled"
            warning["phase"] = phase
        warnings.append(warning)
    return {
        "metadata": {"response_timestamp": timestamp()},
        "data": warnings,
    }
