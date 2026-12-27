"""Shared config-entry setting lookup and entity ID derivation for setup and cleanup."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import SensorEntityDescription

from .const import (
    ATTR_API_NON_NOW_LABEL,
    ATTR_API_NON_TEMP_NOW,
    ATTR_API_NOW_LATER_LABEL,
    ATTR_API_NOW_TEMP_LATER,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_OBSERVATIONS_MONITORED,
    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
    FORECAST_SENSOR_TYPES,
    OBSERVATION_SENSOR_TYPES,
    WARNING_SENSOR_TYPES,
)

_LOGGER = logging.getLogger(__name__)

NOW_LATER_FORECAST_KEYS = frozenset(
    {
        ATTR_API_NON_NOW_LABEL,
        ATTR_API_NON_TEMP_NOW,
        ATTR_API_NOW_LATER_LABEL,
        ATTR_API_NOW_TEMP_LATER,
    }
)

OBSERVATION_DESCRIPTIONS = {desc.key: desc for desc in OBSERVATION_SENSOR_TYPES}
FORECAST_DESCRIPTIONS = {desc.key: desc for desc in FORECAST_SENSOR_TYPES}
WARNING_DESCRIPTIONS = {desc.key: desc for desc in WARNING_SENSOR_TYPES}


def entry_setting(entry: Any, key: str, default: Any = None) -> Any:
    """Read a non-location setting from options before entry data."""
    return entry.options.get(key, entry.data.get(key, default))


def warnings_basename(entry: Any) -> str | None:
    """Return the warnings basename, falling back to forecasts basename."""
    return entry.options.get(
        CONF_WARNINGS_BASENAME,
        entry.data.get(
            CONF_WARNINGS_BASENAME,
            entry.options.get(
                CONF_FORECASTS_BASENAME,
                entry.data.get(CONF_FORECASTS_BASENAME, None),
            ),
        ),
    )


def synthetic_cap_enabled(entry: Any) -> bool:
    """Require warnings, not enrichment or images, for Synthetic-CAP."""
    return (
        entry_setting(entry, CONF_WARNINGS_CREATE) is True
        and entry_setting(entry, CONF_SYNTHETIC_CAP_ALERTS_CREATE, False) is True
    )


def warning_image_cache_enabled(entry: Any) -> bool:
    """Return True when warnings, enrichment, and local image caching are all enabled."""
    return (
        entry_setting(entry, CONF_WARNINGS_CREATE) is True
        and entry_setting(entry, CONF_WARNING_ENRICHMENT, False) is True
        and entry_setting(entry, CONF_WARNING_IMAGE_CACHE, False) is True
    )


def weather_name(entry: Any) -> str:
    """Return the configured base name for weather entities."""
    return entry_setting(entry, CONF_WEATHER_NAME, "Home")


def _configured_descriptions(
    entry: Any,
    keys: Any,
    descriptions: dict[str, SensorEntityDescription],
    kind: str,
) -> list[SensorEntityDescription]:
    resolved: list[SensorEntityDescription] = []
    for key in keys or ():
        description = descriptions.get(key)
        if description is None:
            _LOGGER.warning(
                "Ignoring obsolete %s sensor key %r for entry %s; open Configure and save to remove it",
                kind,
                key,
                getattr(entry, "entry_id", "unknown"),
            )
            continue
        resolved.append(description)
    return resolved


def configured_observation_descriptions(entry: Any) -> list[SensorEntityDescription]:
    """Return valid observation sensor descriptions for an entry."""
    return _configured_descriptions(
        entry,
        entry_setting(entry, CONF_OBSERVATIONS_MONITORED),
        OBSERVATION_DESCRIPTIONS,
        "observation",
    )


def configured_forecast_descriptions(entry: Any) -> list[SensorEntityDescription]:
    """Return valid forecast sensor descriptions for an entry."""
    return _configured_descriptions(
        entry,
        entry_setting(entry, CONF_FORECASTS_MONITORED),
        FORECAST_DESCRIPTIONS,
        "forecast",
    )


def expected_entity_keys(entry: Any) -> set[tuple[str, str]]:
    """Compute the (domain, unique_id) pairs owned by a configured entry."""
    entities_to_keep: set[tuple[str, str]] = set()

    if entry_setting(entry, CONF_OBSERVATIONS_CREATE) is True:
        obs_name = entry_setting(entry, CONF_OBSERVATIONS_BASENAME)
        for description in configured_observation_descriptions(entry):
            entities_to_keep.add(("sensor", f"{obs_name}_{description.key}"))

    if entry_setting(entry, CONF_FORECASTS_CREATE) is True:
        fc_name = entry_setting(entry, CONF_FORECASTS_BASENAME)
        days = entry_setting(entry, CONF_FORECASTS_DAYS, 0) or 0
        for description in configured_forecast_descriptions(entry):
            if description.key in NOW_LATER_FORECAST_KEYS:
                entities_to_keep.add(("sensor", f"{fc_name}_{description.key}"))
            else:
                for day in range(days + 1):
                    entities_to_keep.add(
                        ("sensor", f"{fc_name}_{day}_{description.key}")
                    )

    if entry_setting(entry, CONF_WARNINGS_CREATE) is True:
        warn_name = warnings_basename(entry)
        if warn_name is not None and "warnings" in WARNING_DESCRIPTIONS:
            entities_to_keep.add(("sensor", f"{warn_name}_warnings"))
        if warn_name is not None:
            entities_to_keep.add(("binary_sensor", f"{warn_name}_active_warnings"))
            if synthetic_cap_enabled(entry):
                entities_to_keep.add(("sensor", f"{warn_name}_synthetic_cap_alerts"))

    name = weather_name(entry)
    entities_to_keep.update({("weather", name), ("weather", f"{name}_hourly")})
    return entities_to_keep
