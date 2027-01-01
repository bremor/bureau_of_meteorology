"""Small shared conversions for legacy BoM payloads and presentation."""

import time
from datetime import UTC, datetime

COMPASS_DIRECTIONS = (
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
)


def parse_utc_timestamp(value):
    """Parse an offset-aware timestamp for comparison as a UTC instant."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def response_timestamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def speed_mps_to_kmh(speed_mps):
    return None if speed_mps is None else round(speed_mps * 3.6)


def speed_mps_to_knots(speed_mps):
    return None if speed_mps is None else round(speed_mps * 1.943844)


def wind_direction_from_degrees(direction):
    if direction is None:
        return None
    index = int((float(direction) + 11.25) // 22.5) % 16
    return COMPASS_DIRECTIONS[index]


def format_uv_category(category):
    """Format a legacy UV category for display, including unknown strings."""
    return category.replace("veryhigh", "very high").title()
