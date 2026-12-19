"""Validate and map coordinate warnings to the existing legacy envelope."""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .warning_parser import normalise_warning_text

_SHORT_TITLES = {
    "severe_thunderstorm_warning": "Severe Thunderstorm Warning",
    "severe_weather_warning": "Severe Weather Warning",
    "flood_warning": "Flood Warning",
    "heatwave_warning": "Heatwave Warning",
    "marine_wind_warning": "Marine Wind Warning",
    "ocean_wind_warning": "Ocean Wind Warning",
    "fire_weather_warning": "Fire Weather Warning",
    "sheep_graziers_warning": "Sheep Graziers Warning",
}
_WARNING_ICONS = {
    "severe_thunderstorm_warning": "mdi:weather-lightning",
    "severe_weather_warning": "mdi:weather-cloudy-alert",
    "flood_warning": "mdi:home-flood",
    "heatwave_warning": "mdi:thermometer-high",
    "marine_wind_warning": "mdi:weather-windy",
    "ocean_wind_warning": "mdi:weather-windy",
    "fire_weather_warning": "mdi:fire-alert",
    "sheep_graziers_warning": "mdi:sheep",
}
# Only routes verified in the warning type mapping evidence. No probes.
_PUBLIC_WARNING_SLUGS = {
    "severe_thunderstorm_warning": "severe-thunderstorm-warning",
    "marine_wind_warning": "marine-wind-warning",
}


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


def _normalise_display_fields(warning: dict[str, Any]) -> None:
    """Clean known human-readable fields without altering identifiers or codes."""
    for key in (
        "title",
        "sub_title",
        "short_title",
        "area_summary",
        "phenomena_summary",
    ):
        if key not in warning:
            continue
        value = warning[key]
        cleaned: str | list[str]
        if isinstance(value, list) and key in ("area_summary", "phenomena_summary"):
            # Keep each affected area or phenomenon separate and in source order.
            texts = [normalise_warning_text(item) for item in value]
            cleaned = [text for text in texts if text]
        else:
            cleaned = normalise_warning_text(value)
            if key in ("title", "sub_title", "short_title"):
                # Titles are display labels; HTML paragraph boundaries are spaces.
                cleaned = " ".join(cleaned.split())
        if cleaned:
            warning[key] = cleaned
        else:
            del warning[key]


def map_warning_list(
    warnings_payload: dict[str, Any], *, timestamp: Callable[[], str]
) -> dict[str, Any]:
    """Clean display text and omit nulls while preserving type and phase rules."""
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
        warning["mdi_icon"] = "mdi:alert"
        _normalise_display_fields(warning)
        warning_type = warning.get("type")
        if isinstance(warning_type, str):
            mapped_type = warning_types.get(warning_type, warning_type)
            warning["type"] = mapped_type
            warning["mdi_icon"] = _WARNING_ICONS.get(mapped_type, "mdi:alert")
            if title := _SHORT_TITLES.get(mapped_type):
                warning.setdefault("short_title", title)
            slug = _PUBLIC_WARNING_SLUGS.get(mapped_type)
            product_id = warning.get("id")
            if (
                slug
                and isinstance(product_id, str)
                and re.fullmatch(r"ID[A-Z][0-9]{5}", product_id)
            ):
                warning["warning_url"] = (
                    f"https://www.bom.gov.au/warning/{slug}/{product_id}"
                )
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
        warnings.append(
            {key: value for key, value in warning.items() if value is not None}
        )
    return {
        "metadata": {"response_timestamp": timestamp()},
        "data": warnings,
    }


WarningRevision = tuple[str, datetime]


def _warning_timestamp(value: object) -> datetime | None:
    """Parse an offset-aware source timestamp without guessing a timezone."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            return None
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def warning_revision(warning: object) -> WarningRevision | None:
    """Return an enrichment-eligible product ID and normalized issue instant."""
    if not isinstance(warning, dict):
        return None
    product_id = warning.get("id")
    if not isinstance(product_id, str) or not re.fullmatch(
        r"ID[A-Z][0-9]{5}", product_id
    ):
        return None
    issue = _warning_timestamp(
        warning.get("issue_time", warning.get("issue_datetime_utc"))
    )
    if issue is None or (
        "issue_datetime_utc" in warning
        and _warning_timestamp(warning["issue_datetime_utc"]) != issue
    ):
        return None
    return product_id, issue


def warning_is_expired(warning: dict[str, Any], now: float) -> bool:
    """Only a valid, offset-aware expiry can make a warning ineligible."""
    expiry = _warning_timestamp(
        warning.get("expiry_time", warning.get("expires_datetime_utc"))
    )
    return expiry is not None and expiry.timestamp() <= now


def details_match_revision(payload: object, revision: WarningRevision) -> bool:
    """Require both detail IDs and the metadata issue instant to match."""
    if not isinstance(payload, dict):
        return False
    ref, meta, warning = (payload.get(key) for key in ("ref", "meta", "warning"))
    if not (
        isinstance(ref, dict) and isinstance(meta, dict) and isinstance(warning, dict)
    ):
        return False
    product = ref.get("product")
    product_id, issue = revision
    return (
        isinstance(product, dict)
        and product.get("number") == product_id
        and warning.get("id") == product_id
        and _warning_timestamp(meta.get("issue_datetime_utc")) == issue
    )
