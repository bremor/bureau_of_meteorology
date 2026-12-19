"""Extract structured observations from documented V2 flood warning sections."""

import math
import re
from datetime import datetime
from html import unescape
from typing import NotRequired, TypedDict


class RiverHeight(TypedDict):
    """One source-linked observation, with optional source metadata."""

    location: str
    height: float
    unit: str
    tendency: NotRequired[str]
    observation_time: NotRequired[str]


def _site_name(section: dict) -> str:
    """Require exactly one observation-site geocode, not a forecast site."""
    areas = section.get("area")
    if not isinstance(areas, list):
        return ""
    sites = []
    for area in areas:
        if not isinstance(area, dict) or not isinstance(area.get("geocode"), list):
            return ""
        for code in area["geocode"]:
            if not isinstance(code, dict):
                return ""
            if code.get("type") == "aac:river_obs_site":
                sites.append(code)
    if len(sites) != 1:
        return ""
    name = sites[0].get("name")
    if not isinstance(name, str):
        return ""
    name = unescape(name)
    if "<" in name or ">" in name:
        return ""
    return " ".join(name.split())


def _height(value: object) -> float | None:
    """Accept only finite numeric metres, including zero and negative heights."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    if isinstance(value, str) and not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value.strip()
    ):
        return None
    try:
        height = float(value)
    except (ValueError, OverflowError):
        return None
    return height if math.isfinite(height) else None


def _observation_time(value: object) -> str | None:
    """Retain a valid offset-aware source instant without converting it."""
    if isinstance(value, str):
        try:
            if datetime.fromisoformat(value).utcoffset() is not None:
                return value
        except (ValueError, OverflowError):
            pass
    return None


def parse_river_heights(payload: object) -> list[RiverHeight]:
    """Read only the evidenced one-site/one-measurement flood section shape."""
    if not isinstance(payload, dict):
        return []
    ref, warning = payload.get("ref"), payload.get("warning")
    if not isinstance(ref, dict) or ref.get("type") != "WFL":
        return []
    if not isinstance(warning, dict) or not isinstance(warning.get("info"), list):
        return []
    result: list[RiverHeight] = []
    for section in warning["info"]:
        if not isinstance(section, dict) or section.get("type") != "WFL":
            continue
        rows = section.get("river_site_obs")
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or not isinstance(rows[0], dict)
        ):
            continue
        location = _site_name(section)
        row = rows[0]
        height = _height(row.get("height_m"))
        if not location or height is None:
            continue
        observation: RiverHeight = {"location": location, "height": height, "unit": "m"}
        tendency = row.get("height_change_tendency")
        if isinstance(tendency, str) and tendency.strip().lower() in {
            "rising",
            "falling",
            "steady",
        }:
            observation["tendency"] = tendency.strip().lower()
        if timestamp := _observation_time(row.get("height_obs_datetime_utc")):
            observation["observation_time"] = timestamp
        result.append(observation)
    return result
