"""Resolve BoM weather icons without I/O or a dependency on Home Assistant."""

from datetime import datetime

from .const import DAY_NIGHT_DESCRIPTORS, ICON_CODE_MAP, MAP_MDI_ICON


def resolve_weather_descriptor(
    condition: int | str | None, is_daytime: bool | None = None
) -> str | None:
    """Return the legacy descriptor for a BoM code or known descriptor.

    Unknown daylight preserves the source descriptor for compatibility; it does
    not assert that it is daytime. Unknown weather remains unknown.
    """
    if isinstance(condition, int) and not isinstance(condition, bool):
        descriptor = ICON_CODE_MAP.get(condition)
    elif isinstance(condition, str) and condition in MAP_MDI_ICON:
        descriptor = condition
    else:
        return None

    if descriptor is not None and (variants := DAY_NIGHT_DESCRIPTORS.get(descriptor)):
        if is_daytime is True:
            return variants[0]
        if is_daytime is False:
            return variants[1]
    return descriptor


def resolve_weather_icon(
    condition: int | str | None, is_daytime: bool | None = None
) -> str | None:
    """Return the MDI icon for a BoM code or known descriptor and daylight."""
    return MAP_MDI_ICON.get(resolve_weather_descriptor(condition, is_daytime))


def is_daytime_at(
    timestamp: datetime, solar_times: tuple[datetime, datetime] | None
) -> bool | None:
    """Evaluate an instant against already validated sunrise and sunset."""
    if solar_times is None:
        return None
    sunrise, sunset = solar_times
    return sunrise <= timestamp < sunset
