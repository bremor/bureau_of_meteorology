"""Shared payload checks for BoM forecast selection and collection."""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from .api_client import _parse_utc_timestamp


def valid_date(value: Any) -> bool:
    if _parse_utc_timestamp(value) is not None:
        return True
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def mapping_or_none(value: Any) -> bool:
    return value is None or isinstance(value, dict)


def valid_place_details(payload: Any) -> bool:
    if not isinstance(payload, dict) or not isinstance(payload.get("place"), dict):
        return False
    place = payload["place"]
    if not mapping_or_none(place.get("coordinate")):
        return False
    hierarchy = place.get("location_hierarchy")
    if not mapping_or_none(hierarchy):
        return False
    if isinstance(hierarchy, dict) and not mapping_or_none(hierarchy.get("nearest")):
        return False
    gridcells = place.get("gridcells")
    if not mapping_or_none(gridcells):
        return False
    return not isinstance(gridcells, dict) or mapping_or_none(gridcells.get("forecast"))


def valid_numbers(data: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return all(
        (value := data.get(key)) is None
        or (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
        for key in keys
    )


def _valid_air_fields(item: dict[str, Any]) -> bool:
    if not mapping_or_none(item.get("atm")):
        return False
    air = item.get("atm") or {}
    if not mapping_or_none(air.get("surf_air")):
        return False
    air = air.get("surf_air") or {}
    if not all(
        mapping_or_none(air.get(key))
        for key in ("weather", "precip", "radiation", "wind")
    ):
        return False
    weather = air.get("weather") or {}
    icon_code = weather.get("icon_code")
    return (
        (icon_code is None or isinstance(icon_code, (str, int)))
        and valid_numbers(
            air, ("temp_max_cel", "temp_min_cel", "temp_cel", "hum_relative_percent")
        )
        and valid_numbers(
            air.get("precip") or {},
            (
                "exceeding_75percentchance_total_mm",
                "exceeding_25percentchance_total_mm",
                "exceeding_50percentchance_total_mm",
                "any_probability_percent",
                "precip_any_probability_percent",
            ),
        )
        and valid_numbers(
            air.get("radiation") or {}, ("uv_clear_sky_max_code", "uv_clear_sky_code")
        )
        and valid_numbers(
            air.get("wind") or {},
            ("dirn_10m_deg_t", "speed_10m_avg_mps", "gust_speed_10m_max_mps"),
        )
    )


def valid_daily(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), dict)
        or not mapping_or_none(payload.get("meta"))
    ):
        return False
    rows = payload["fcst"].get("daily")
    return (
        isinstance(rows, list)
        and bool(rows)
        and all(
            isinstance(item, dict)
            and valid_date(item.get("date_utc"))
            and _valid_air_fields(item)
            for item in rows
        )
    )


def valid_hourly(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), list)
        or not mapping_or_none(payload.get("meta"))
    ):
        return False
    days = payload["fcst"]
    if not days or not all(
        isinstance(day, dict) and isinstance(day.get("1hourly", []), list)
        for day in days
    ):
        return False
    rows = [item for day in days for item in day.get("1hourly", [])]
    return bool(rows) and all(
        isinstance(item, dict)
        and _parse_utc_timestamp(item.get("time_utc")) is not None
        and _valid_air_fields(item)
        for item in rows
    )


def valid_optional_daily(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), dict)
        or not mapping_or_none(payload.get("meta"))
    ):
        return False
    rows = payload["fcst"].get("daily")
    if not isinstance(rows, list):
        return False
    for row in rows:
        if (
            not isinstance(row, dict)
            or not _valid_air_fields(row)
            or (row.get("date_utc") is not None and not valid_date(row["date_utc"]))
        ):
            return False
        if not mapping_or_none(row.get("terr")):
            return False
        terrain = row.get("terr") or {}
        if not mapping_or_none(row.get("astro")) or not mapping_or_none(
            terrain.get("surf_land")
        ):
            return False
    return True


def valid_three_hourly(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), list)
        or not payload["fcst"]
    ):
        return False
    has_rows = False
    for day in payload["fcst"]:
        if not isinstance(day, dict) or not isinstance(day.get("3hourly", []), list):
            return False
        buckets = day.get("3hourly", [])
        if buckets:
            has_rows = True
        if not all(
            isinstance(row, dict)
            and _valid_air_fields(row)
            and all(
                row.get(key) is None or _parse_utc_timestamp(row[key]) is not None
                for key in ("start_time_utc", "end_time_utc")
            )
            for row in buckets
        ):
            return False
    return has_rows
