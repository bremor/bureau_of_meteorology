"""Resolve BoM weather presentation and daylight without I/O."""

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .const import DAY_NIGHT_DESCRIPTORS, ICON_CODE_MAP, WEATHER_PRESENTATIONS


@dataclass(frozen=True)
class WeatherPresentation:
    """Consistent public descriptor, HA condition and MDI icon."""

    descriptor: str | None
    condition: str | None
    icon: str | None


def resolve_weather(
    condition: int | str | None, is_daytime: bool | None = None
) -> WeatherPresentation:
    """Resolve a code or legacy descriptor, without inventing unknown weather.

    Unknown daylight preserves the supplied descriptor for compatibility.
    """
    descriptor = None
    if isinstance(condition, int) and not isinstance(condition, bool):
        descriptor = ICON_CODE_MAP.get(condition)
    elif isinstance(condition, str) and condition in WEATHER_PRESENTATIONS:
        descriptor = condition
    variants = DAY_NIGHT_DESCRIPTORS.get(descriptor) if descriptor is not None else None
    if variants:
        if is_daytime is True:
            descriptor = variants[0]
        elif is_daytime is False:
            descriptor = variants[1]
    ha_condition, icon = WEATHER_PRESENTATIONS[descriptor]
    return WeatherPresentation(descriptor, ha_condition, icon)


def resolve_weather_descriptor(
    condition: int | str | None, is_daytime: bool | None = None
) -> str | None:
    """Compatibility facade for descriptor-only callers."""
    return resolve_weather(condition, is_daytime).descriptor


def resolve_weather_icon(
    condition: int | str | None, is_daytime: bool | None = None
) -> str | None:
    """Compatibility facade for icon-only callers."""
    return resolve_weather(condition, is_daytime).icon


def is_daytime_at(
    timestamp: datetime, solar_times: tuple[datetime, datetime] | None
) -> bool | None:
    """Evaluate an aware instant against validated sunrise and sunset."""
    if solar_times is None or timestamp.utcoffset() is None:
        return None
    sunrise, sunset = solar_times
    if sunrise.utcoffset() is None or sunset.utcoffset() is None:
        return None
    sunrise, sunset = sunrise.astimezone(UTC), sunset.astimezone(UTC)
    if sunrise >= sunset:
        return None
    return sunrise <= timestamp.astimezone(UTC) < sunset


def daylight_for_location(timestamp, timezone, solar_times_by_date):
    """Resolve daylight for the instant's local date, not the forecast hour."""
    try:
        zone = ZoneInfo(timezone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None
    if timestamp.utcoffset() is None:
        return None
    local_date = timestamp.astimezone(zone).date().isoformat()
    return is_daytime_at(timestamp, solar_times_by_date.get(local_date))
