"""Choose a current condition without inventing weather from missing data."""

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_CONDITION_CACHE_AGE = 15 * 60


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def resolve_condition(daily, hourly, cache, location_timezone, valid_descriptors, now):
    """Prefer today's daily icon, then the current hour from a fresh fetch."""
    descriptor, source, _ = resolve_condition_with_daytime(
        daily, hourly, cache, location_timezone, valid_descriptors, now
    )
    return descriptor, source


def resolve_condition_with_daytime(
    daily, hourly, cache, location_timezone, valid_descriptors, now
):
    """Return the current descriptor, source, and location daylight status."""
    try:
        local_zone = ZoneInfo(location_timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None, "unavailable", None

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

    current_is_daytime = None
    if fresh("daily_forecasts"):
        for row in rows(daily):
            stamp = _timestamp(row.get("date"))
            descriptor = row.get("current_icon_descriptor", row.get("icon_descriptor"))
            if (
                stamp is not None
                and stamp.astimezone(local_zone).date()
                == now.astimezone(local_zone).date()
            ):
                daytime = row.get("current_is_daytime")
                if isinstance(daytime, bool):
                    current_is_daytime = daytime
                if isinstance(descriptor, str) and descriptor in valid_descriptors:
                    return descriptor, "daily", current_is_daytime

    if fresh("hourly_forecasts"):
        for row in rows(hourly):
            stamp = _timestamp(row.get("time"))
            descriptor = row.get("icon_descriptor")
            if (
                stamp is not None
                and stamp <= now < stamp + timedelta(hours=1)
                and isinstance(descriptor, str)
                and descriptor in valid_descriptors
            ):
                if current_is_daytime is None:
                    is_night = row.get("is_night")
                    if isinstance(is_night, bool):
                        current_is_daytime = not is_night
                return descriptor, "hourly", current_is_daytime

    return None, "unavailable", None
