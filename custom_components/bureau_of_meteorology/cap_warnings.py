"""Pure transformations of existing BoM warning data for optional CAP entities."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

# The priority order is independent of the order returned by BoM.
SEVERITY_RANK = {"EXT": 4, "SEV": 3, "MOD": 2, "MIN": 1}
ACTIVE_PHASES = {"alert", "active", "new", "renewal", "update"}

# CAP awareness type codes used by the Platinum weather card.
AWARENESS_TYPES = {
    "heatwave_warning": "5; high-temperature",
    "fire_weather_warning": "8; forest-fire",
    "marine_wind_warning": "1; wind",
}
AWARENESS_LEVELS = {
    4: "4; red; Extreme",
    3: "3; orange; Severe",
    2: "2; yellow; Moderate",
    1: "1; green; Minor",
}


def _expiry(warning: dict[str, Any]) -> datetime | None:
    """Parse an ISO timestamp; missing or invalid timestamps do not crash entities."""
    value = warning.get("expires_datetime_utc") or warning.get("expiry_time")
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(UTC) if parsed.tzinfo else None
    except ValueError:
        return None


def active_warnings(
    warnings: list[dict[str, Any]] | None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Return independently copied, prioritised active warnings.

    Unknown phases are not treated as active. Expired warnings are excluded.
    A missing expiry is retained when the upstream phase is active.
    """
    now = now or datetime.now(UTC)
    result = []
    for warning in warnings or []:
        if not isinstance(warning, dict):
            continue
        if str(warning.get("phase", "")).lower() not in ACTIVE_PHASES:
            continue
        expires = _expiry(warning)
        if expires is not None and expires <= now:
            continue
        codes = warning.get("severity_code") or []
        if isinstance(codes, str):
            codes = [codes]
        rank = max((SEVERITY_RANK.get(code, 0) for code in codes), default=0)
        result.append({**warning, "rank": rank})
    return sorted(
        result,
        key=lambda item: (
            -item["rank"],
            str(item.get("issue_datetime_utc") or ""),
            str(item.get("id") or ""),
        ),
    )


def cap_attributes(warnings: list[dict[str, Any]]) -> dict[str, Any]:
    """Build CAP-card attributes from the highest-priority warning."""
    attrs: dict[str, Any] = {
        "warning_count": len(warnings),
        "active_warnings": warnings,
    }
    if not warnings:
        return attrs
    first = warnings[0]
    rank = first["rank"]
    attrs.update(
        awareness_type=AWARENESS_TYPES.get(first.get("type"), "0; unknown"),
        awareness_level=AWARENESS_LEVELS.get(rank, "0; unknown; Unknown"),
        event=first.get("title") or "",
        headline=first.get("sub_title") or "",
        expires=first.get("expires_datetime_utc") or first.get("expiry_time") or "",
        description=first.get("description") or "",
    )
    return attrs
