"""Choose a current condition without inventing weather from missing data."""

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .PyBoM.const import MAP_CONDITION
from .PyBoM.weather_mapping import daylight_for_location, resolve_weather

MAX_CONDITION_CACHE_AGE = 15 * 60


def is_fresh(cache, key, now):
    """A successful fetch must be recent, finite and not in the future."""
    fetched = cache.get(key, {}).get("timestamp")
    return (
        isinstance(fetched, (int, float))
        and not isinstance(fetched, bool)
        and math.isfinite(fetched)
        and 0 <= now.timestamp() - fetched <= MAX_CONDITION_CACHE_AGE
    )


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def select_current_condition(hourly, cache, location_timezone, valid_descriptors, now):
    """Use only a fresh forecast covering the current instant."""
    try:
        ZoneInfo(location_timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None, "unavailable"

    def fresh(key):
        fetched = cache.get(key, {}).get("timestamp")
        return (
            isinstance(fetched, (int, float))
            and math.isfinite(fetched)
            and 0 <= now.timestamp() - fetched <= MAX_CONDITION_CACHE_AGE
        )

    def rows(payload):
        data = payload.get("data") if isinstance(payload, dict) else None
        return (
            (row for row in data if isinstance(row, dict))
            if isinstance(data, list)
            else ()
        )

    if fresh("daily_forecasts"):
        for row in rows(daily):
            stamp = _timestamp(row.get("date"))
            descriptor = row.get("current_icon_descriptor", row.get("icon_descriptor"))
            if (
                stamp is not None
                and stamp.astimezone(local_zone).date()
                == now.astimezone(local_zone).date()
                and isinstance(descriptor, str)
                and descriptor in valid_descriptors
            ):
                return descriptor, "daily"

    if fresh("hourly_forecasts") and (
        "three_hourly_forecasts" not in cache or fresh("three_hourly_forecasts")
    ):
        for row in rows(hourly):
            stamp = _timestamp(row.get("time"))
            descriptor = row.get("icon_descriptor")
            if (
                stamp is not None
                and stamp <= now < stamp + timedelta(hours=1)
                and isinstance(descriptor, str)
                and descriptor in valid_descriptors
            ):
                return descriptor, "hourly"
    return None, "unavailable"


def resolve_condition(daily, hourly, cache, location_timezone, valid_descriptors, now):
    """Compatibility facade; daily summaries are never current conditions."""
    return select_current_condition(
        hourly, cache, location_timezone, valid_descriptors, now
    )


def resolve_current_weather(daily, hourly, cache, location_timezone, now):
    """Resolve current presentation and daylight independently of the daily icon."""
    descriptor, source = select_current_condition(
        hourly, cache, location_timezone, MAP_CONDITION, now
    )
    solar_times = (
        (daily or {}).get("solar_times_by_date", {})
        if is_fresh(cache, "daily_forecasts", now)
        else {}
    )
    daytime = daylight_for_location(now, location_timezone, solar_times)
    return resolve_weather(descriptor, daytime), source, daytime
