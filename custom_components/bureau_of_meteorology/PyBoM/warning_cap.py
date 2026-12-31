"""Derive local Synthetic-CAP records, not official BOM CAP messages."""

import re
from datetime import UTC, datetime
from typing import Any

from .warning_common import WARNING_PRODUCT_ID_PATTERN
from .warning_mapper import warning_revision

# BOM Warning Products User Guide, Appendix A, Table 23. Cancellation-only
# records are filtered by warning_activity before this mapper is called.
_SEVERITY_CODES = {
    "WBU": {"STD": "Moderate"},
    "WFW": {"HIGH": "Moderate", "EXT": "Severe", "CAT": "Extreme"},
    "WFL": {"MIN": "Minor", "MOD": "Moderate", "MAJ": "Severe"},
    "WFT": {
        "MIN": "Minor",
        "MOD": "Moderate",
        "MINMOD": "Moderate",
        "MAJ": "Severe",
        "MINMAJ": "Severe",
        "MODMAJ": "Severe",
    },
    "WFR": {"STD": "Moderate", "SEV": "Severe"},
    "WHS": {"STD": "Moderate"},
    "WMS": {
        "SMCRFT": "Moderate",
        "STR": "Moderate",
        "GALE": "Moderate",
        "STO": "Severe",
        "HURR": "Extreme",
    },
    "WRW": {"STD": "Moderate"},
    "WSG": {"STD": "Moderate", "SEV": "Severe"},
    "WTC": {
        "TCLOW": "Moderate",
        "TCCAT1": "Moderate",
        "TCCAT2": "Severe",
        "TCCAT3": "Severe",
        "TCCAT4": "Extreme",
        "TCCAT5": "Extreme",
    },
}
_TYPE_ALIASES = {"STW": "WST", "SWW": "WSW"}

# Local presentation extension, not an official BOM CAP severity code.
_AWARENESS_LEVELS = {
    "Minor": "2; yellow; Moderate",
    "Moderate": "2; yellow; Moderate",
    "Severe": "3; orange; Severe",
    "Extreme": "4; red; Extreme",
}
_BOM = "Bureau of Meteorology"
# Reject sub-microsecond timestamps rather than silently collide on identifiers.
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_WARNING_URL = re.compile(
    rf"https://www\.bom\.gov\.au/warning/[a-z-]+/{WARNING_PRODUCT_ID_PATTERN}"
)


def _text(value: object) -> str:
    """Read an already normalised, nonempty text value."""
    return value.strip() if isinstance(value, str) else ""


def _texts(value: object) -> list[str]:
    """Read scalar or list text without stringifying malformed entries."""
    values = value if isinstance(value, list) else [value]
    return [text for item in values if (text := _text(item))]


def _timestamp(value: object) -> datetime | None:
    """Accept only precise, offset-aware source timestamps."""
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _source_timestamp(
    warning: dict[str, Any], primary: str, raw: str
) -> datetime | None:
    """Do not publish conflicting normalised and raw timestamps."""
    instant = _timestamp(warning.get(primary, warning.get(raw)))
    if raw in warning and _timestamp(warning[raw]) != instant:
        return None
    return instant


def _severity(warning: dict[str, Any], code: str) -> str:
    """Map only unambiguous active severity codes within a product family."""
    if code in ("WFL", "WFT") and (
        _text(warning.get("phase")).casefold() in {"final", "fin"}
        or re.match(
            r"final flood (?:warning|watch)\b",
            _text(warning.get("title")),
            re.IGNORECASE,
        )
    ):
        return "Unknown"
    if code == "WFT" and _text(warning.get("area_state_code")).upper() != "NSW":
        return "Unknown"
    raw = warning.get("severity_code")
    values = raw if isinstance(raw, list) else [raw]
    codes = [_text(value).upper() for value in values]
    if not all(codes):
        return "Unknown"
    mapping = _SEVERITY_CODES.get(code, {})
    severities = {mapping.get(value, "Unknown") for value in codes if value != "CAN"}
    return severities.pop() if len(severities) == 1 else "Unknown"


def _parameters(warning: dict[str, Any]) -> list[dict[str, str]]:
    """Retain source metadata without copying the entire warning object."""
    fields = (
        ("id", "ProductID"),
        ("type", "WarningType"),
        ("severity_code", "SeverityCode"),
        ("phase", "Phase"),
        ("issue_type", "IssueType"),
        ("area_state_code", "State"),
        ("phenomena_summary", "Phenomena"),
        ("next_issue", "NextIssue"),
        ("validity_period", "ValidityPeriod"),
    )
    return [
        {"valueName": f"BOM:{name}", "value": value}
        for field, name in fields
        for value in _texts(warning.get(field))
    ]


def map_warning_to_cap(warning: dict[str, Any]) -> dict[str, Any]:
    """Map one active normalised warning to a flat, independent alert record.

    No activity filtering, clock, network access, HA dependencies or source
    mutation. Unknown metadata never suppresses an active source record.
    """
    raw_code = _text(warning.get("type_code"))
    code = _TYPE_ALIASES.get(raw_code.upper(), raw_code.upper())
    severity = _severity(warning, code)
    alert: dict[str, Any] = {
        "source": _BOM,
        "senderName": _BOM,
        "language": "en-AU",
        "severity": severity,
        "urgency": "Unknown",
        "certainty": "Unknown",
    }
    if raw_code:
        alert["eventCode"] = [{"valueName": "BOM:TypeCode", "value": raw_code}]
    if level := _AWARENESS_LEVELS.get(severity):
        alert["awareness_level"] = level
    if event := _text(warning.get("short_title")) or _text(warning.get("title")):
        alert["event"] = event
    sent = _source_timestamp(warning, "issue_time", "issue_datetime_utc")
    if sent is not None:
        alert["sent"] = sent.isoformat()
        if (revision := warning_revision(warning)) is not None:
            alert["identifier"] = f"synthetic-bom:{revision[0]}:{sent.isoformat()}"
    expires = _source_timestamp(warning, "expiry_time", "expires_datetime_utc")
    if expires is not None:
        alert["expires"] = expires.isoformat()
    issue_type = _text(warning.get("issue_type")).casefold()
    phase = _text(warning.get("phase")).casefold()
    if issue_type in {"alert", "update"} and phase not in {
        "can",
        "cancel",
        "cancelled",
        "canceled",
        "cancellation",
    }:
        alert["msgType"] = issue_type.title()
    for source, target in (("title", "headline"), ("safety_advice", "instruction")):
        if value := _text(warning.get(source)):
            alert[target] = value
    description = dict.fromkeys(
        text
        for field in ("summary", "weather_situation", "details")
        for text in _texts(warning.get(field))
    )
    if description:
        alert["description"] = "\n\n".join(description)
    if areas := _texts(warning.get("area_summary")):
        alert["areaDesc"] = "; ".join(areas)
    url = _text(warning.get("warning_url"))
    if _WARNING_URL.fullmatch(url) and url.rsplit("/", 1)[-1] == warning.get("id"):
        alert["web"] = url
    if parameters := _parameters(warning):
        alert["parameter"] = parameters
    return alert


def map_warnings_to_cap(active: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transform a validated active snapshot in source order, including duplicates."""
    return [map_warning_to_cap(warning) for warning in active]


def representative_alert_attributes(alerts: list[dict[str, Any]]) -> dict[str, Any]:
    """Select one alert for presentation without changing the canonical array.

    Highest known CAP severity wins, with source order breaking ties. Unknown
    severity is unclassified, not safe; if all are unknown, use the first.
    Only scalar presentation fields are copied, never the full alert array.
    """
    attributes: dict[str, Any] = {"synthetic": True, "warning_count": len(alerts)}
    if not alerts:
        return attributes
    rank = {"Minor": 1, "Moderate": 2, "Severe": 3, "Extreme": 4}
    selected = max(alerts, key=lambda alert: rank.get(alert["severity"], 0))
    for field in (
        "event",
        "headline",
        "severity",
        "expires",
        "awareness_level",
        "description",
    ):
        if field in selected:
            attributes[field] = selected[field]
    return attributes
