"""Unit tests for the shared BoM weather presentation module."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.const import (
    DAY_NIGHT_DESCRIPTORS,
    ICON_CODE_MAP,
    MAP_CONDITION,
    MAP_MDI_ICON,
    WEATHER_PRESENTATIONS,
)
from custom_components.bureau_of_meteorology.PyBoM.weather_mapping import (
    WeatherPresentation,
    daylight_for_location,
    is_daytime_at,
    resolve_weather,
    resolve_weather_descriptor,
    resolve_weather_icon,
)


@pytest.mark.parametrize(
    ("condition", "daytime", "descriptor", "icon"),
    [
        (4, True, "cloudy", "mdi:weather-cloudy"),
        (4, False, "cloudy", "mdi:weather-cloudy"),
        (4, None, "cloudy", "mdi:weather-cloudy"),
        ("cloudy", False, "cloudy", "mdi:weather-cloudy"),
        (1, False, "clear", "mdi:weather-night"),
        (2, True, "sunny", "mdi:weather-sunny"),
        (3, False, "partly-cloudy-night", "mdi:weather-night-partly-cloudy"),
        (
            "partly-cloudy-day",
            False,
            "partly-cloudy-night",
            "mdi:weather-night-partly-cloudy",
        ),
        ("partly-cloudy-night", True, "partly-cloudy-day", "mdi:weather-partly-cloudy"),
        ("mostly_sunny", False, "clear", "mdi:weather-night"),
        (12, False, "rain", "mdi:weather-pouring"),
        (999, False, None, None),
        (True, True, None, None),
        (None, False, None, None),
        ([], True, None, None),
    ],
)
def test_shared_weather_icon_resolver(condition, daytime, descriptor, icon):
    assert resolve_weather_descriptor(condition, daytime) == descriptor
    assert resolve_weather_icon(condition, daytime) == icon


# Independent expectations for every numeric code; daylight changes only clear/partly cloudy.
@pytest.mark.parametrize(
    ("code", "descriptor", "condition", "icon"),
    [
        (4, "cloudy", "cloudy", "mdi:weather-cloudy"),
        (6, "hazy", "cloudy", "mdi:weather-hazy"),
        (8, "light_shower", "rainy", "mdi:weather-light-showers"),
        (9, "windy", "windy", "mdi:weather-windy"),
        (10, "fog", "fog", "mdi:weather-fog"),
        (11, "shower", "rainy", "mdi:weather-rainy"),
        (12, "rain", "rainy", "mdi:weather-pouring"),
        (13, "dusty", "cloudy", "mdi:weather-hazy"),
        (14, "frost", "snowy", "mdi:snowflake-melt"),
        (15, "snow", "snowy", "mdi:weather-snowy"),
        (16, "storm", "lightning-rainy", "mdi:weather-lightning-rainy"),
        (17, "light_shower", "rainy", "mdi:weather-light-showers"),
    ],
)
@pytest.mark.parametrize("daytime", [True, False, None])
def test_non_solar_weather_does_not_change(code, descriptor, condition, icon, daytime):
    assert resolve_weather(code, daytime) == WeatherPresentation(
        descriptor, condition, icon
    )


@pytest.mark.parametrize(
    ("code", "daytime", "expected"),
    [
        (1, True, ("sunny", "sunny", "mdi:weather-sunny")),
        (1, False, ("clear", "clear-night", "mdi:weather-night")),
        (1, None, ("sunny", "sunny", "mdi:weather-sunny")),
        (2, True, ("sunny", "sunny", "mdi:weather-sunny")),
        (2, False, ("clear", "clear-night", "mdi:weather-night")),
        (2, None, ("clear", "clear-night", "mdi:weather-night")),
        (3, True, ("partly-cloudy-day", "partlycloudy", "mdi:weather-partly-cloudy")),
        (
            3,
            False,
            ("partly-cloudy-night", "partlycloudy", "mdi:weather-night-partly-cloudy"),
        ),
        (3, None, ("partly_cloudy", "partlycloudy", "mdi:weather-partly-cloudy")),
    ],
)
def test_solar_weather_variants(code, daytime, expected):
    assert resolve_weather(code, daytime) == WeatherPresentation(*expected)


@pytest.mark.parametrize("value", [None, 999, True, [], {}, "unknown", 3.0])
def test_unknown_weather_is_not_clear(value):
    assert resolve_weather(value, False) == WeatherPresentation(None, None, None)


@pytest.mark.parametrize(
    "timezone",
    [
        "Australia/Brisbane",
        "Australia/Perth",
        "Australia/Darwin",
        "Australia/Adelaide",
        "Australia/Sydney",
        "Australia/Hobart",
        "Australia/Lord_Howe",
    ],
)
@pytest.mark.parametrize("month", [1, 7])
def test_location_solar_boundaries(timezone, month):
    zone = ZoneInfo(timezone)
    sunrise = datetime(2026, month, 15, 6, 15, tzinfo=zone)
    sunset = sunrise.replace(hour=18)
    dates = {sunrise.date().isoformat(): (sunrise, sunset)}
    for instant, expected in (
        (sunrise - timedelta(seconds=1), False),
        (sunrise, True),
        (sunset - timedelta(seconds=1), True),
        (sunset, False),
        (sunset + timedelta(hours=12), None),
    ):
        assert (
            daylight_for_location(instant.astimezone(UTC), timezone, dates) is expected
        )


def test_missing_or_invalid_solar_times():
    now = datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert is_daytime_at(now, None) is None
    assert is_daytime_at(now, (now, now)) is None
    assert is_daytime_at(now, (now.replace(tzinfo=None), now)) is None
    assert (
        is_daytime_at(now.replace(tzinfo=None), (now, now + timedelta(hours=1))) is None
    )
    assert daylight_for_location(now, "invalid", {}) is None


def test_constant_tables_are_consistent():
    """Every descriptor and daylight variant has a single presentation."""
    assert set(ICON_CODE_MAP.values()) <= WEATHER_PRESENTATIONS.keys()
    assert DAY_NIGHT_DESCRIPTORS.keys() <= WEATHER_PRESENTATIONS.keys()
    for variants in DAY_NIGHT_DESCRIPTORS.values():
        assert set(variants) <= WEATHER_PRESENTATIONS.keys()
    for descriptor, (condition, icon) in WEATHER_PRESENTATIONS.items():
        assert MAP_CONDITION[descriptor] == condition
        assert MAP_MDI_ICON[descriptor] == icon
        assert resolve_weather(descriptor) == WeatherPresentation(
            descriptor, condition, icon
        )
