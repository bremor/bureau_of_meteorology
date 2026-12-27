"""Constants for PyBoM."""

# BoM numeric codes map to existing public descriptors.
ICON_CODE_MAP = {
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

# Only clear and partly cloudy weather have daylight variants.
DAY_NIGHT_DESCRIPTORS = {
    "sunny": ("sunny", "clear"),
    "clear": ("sunny", "clear"),
    "mostly_sunny": ("mostly_sunny", "clear"),
    "partly_cloudy": ("partly-cloudy-day", "partly-cloudy-night"),
    "partly-cloudy-day": ("partly-cloudy-day", "partly-cloudy-night"),
    "partly-cloudy-night": ("partly-cloudy-day", "partly-cloudy-night"),
}

# Descriptor -> (Home Assistant weather condition, MDI icon).
WEATHER_PRESENTATIONS = {
    "clear": ("clear-night", "mdi:weather-night"),
    "cloudy": ("cloudy", "mdi:weather-cloudy"),
    "cyclone": ("exceptional", "mdi:weather-hurricane"),
    "dust": ("cloudy", "mdi:weather-hazy"),
    "dusty": ("cloudy", "mdi:weather-hazy"),
    "fog": ("fog", "mdi:weather-fog"),
    "frost": ("snowy", "mdi:snowflake-melt"),
    "haze": ("cloudy", "mdi:weather-hazy"),
    "hazy": ("cloudy", "mdi:weather-hazy"),
    "heavy_shower": ("rainy", "mdi:weather-pouring"),
    "heavy_showers": ("rainy", "mdi:weather-pouring"),
    "light_rain": ("rainy", "mdi:weather-partly-rainy"),
    "light_shower": ("rainy", "mdi:weather-light-showers"),
    "light_showers": ("rainy", "mdi:weather-light-showers"),
    "mostly_sunny": ("sunny", "mdi:weather-sunny"),
    "partly-cloudy-day": ("partlycloudy", "mdi:weather-partly-cloudy"),
    "partly-cloudy-night": ("partlycloudy", "mdi:weather-night-partly-cloudy"),
    "partly_cloudy": ("partlycloudy", "mdi:weather-partly-cloudy"),
    "rain": ("rainy", "mdi:weather-pouring"),
    "shower": ("rainy", "mdi:weather-rainy"),
    "showers": ("rainy", "mdi:weather-rainy"),
    "snow": ("snowy", "mdi:weather-snowy"),
    "storm": ("lightning-rainy", "mdi:weather-lightning-rainy"),
    "storms": ("lightning-rainy", "mdi:weather-lightning-rainy"),
    "sunny": ("sunny", "mdi:weather-sunny"),
    "tropical_cyclone": ("exceptional", "mdi:weather-hurricane"),
    "wind": ("windy", "mdi:weather-windy"),
    "windy": ("windy", "mdi:weather-windy"),
    None: (None, None),
}

# Derived views for existing consumers; one authoritative presentation table.
MAP_CONDITION = {key: value[0] for key, value in WEATHER_PRESENTATIONS.items()}
MAP_MDI_ICON = {key: value[1] for key, value in WEATHER_PRESENTATIONS.items()}

MAP_UV = {
    "extreme": "Extreme",
    "veryhigh": "Very High",
    "high": "High",
    "moderate": "Moderate",
    "low": "Low",
    None: None,
}
