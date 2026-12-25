"""Constants for PyBoM."""

# Translate numeric BOM icons to legacy public icon descriptors.
ICON_CODE_MAP: dict[int, str] = {
    1: "sunny",
    2: "clear",
    3: "partly_cloudy",
    4: "cloudy",
    6: "hazy",
    8: "light_shower",
    9: "windy",
    10: "fog",
    11: "shower",
    12: "rain",
    13: "dusty",
    14: "frost",
    15: "snow",
    16: "storm",
    17: "light_shower",
}

# Day/night variants of legacy descriptors (day, night). Other weather
# conditions do not change with daylight. Keep the public descriptor aliases.
DAY_NIGHT_DESCRIPTORS: dict[str, tuple[str, str]] = {
    "sunny": ("sunny", "clear"),
    "clear": ("sunny", "clear"),
    "mostly_sunny": ("mostly_sunny", "clear"),
    "partly_cloudy": ("partly-cloudy-day", "partly-cloudy-night"),
    "partly-cloudy-day": ("partly-cloudy-day", "partly-cloudy-night"),
    "partly-cloudy-night": ("partly-cloudy-day", "partly-cloudy-night"),
}

MAP_MDI_ICON = {
    "clear": "mdi:weather-night",
    "cloudy": "mdi:weather-cloudy",
    "cyclone": "mdi:weather-hurricane",
    "dust": "mdi:weather-hazy",
    "dusty": "mdi:weather-hazy",
    "fog": "mdi:weather-fog",
    "frost": "mdi:snowflake-melt",
    "haze": "mdi:weather-hazy",
    "hazy": "mdi:weather-hazy",
    "heavy_shower": "mdi:weather-pouring",
    "heavy_showers": "mdi:weather-pouring",
    "light_rain": "mdi:weather-partly-rainy",
    "light_shower": "mdi:weather-light-showers",
    "light_showers": "mdi:weather-light-showers",
    "mostly_sunny": "mdi:weather-sunny",
    "partly-cloudy-day": "mdi:weather-partly-cloudy",
    "partly-cloudy-night": "mdi:weather-night-partly-cloudy",
    "partly_cloudy": "mdi:weather-partly-cloudy",
    "rain": "mdi:weather-pouring",
    "shower": "mdi:weather-rainy",
    "showers": "mdi:weather-rainy",
    "snow": "mdi:weather-snowy",
    "storm": "mdi:weather-lightning-rainy",
    "storms": "mdi:weather-lightning-rainy",
    "sunny": "mdi:weather-sunny",
    "tropical_cyclone": "mdi:weather-hurricane",
    "wind": "mdi:weather-windy",
    "windy": "mdi:weather-windy",
    None: None,
}
MAP_UV = {
    "extreme": "Extreme",
    "veryhigh": "Very High",
    "high": "High",
    "moderate": "Moderate",
    "low": "Low",
    None: None,
}
