"""Platform for sensor integration."""

import logging
import math  # Required for calculated observations (e.g dew point)
import string
import zoneinfo
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import iso8601
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ATTRIBUTION,
    ATTR_DATE,
    ATTR_STATE,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import BomDataUpdateCoordinator
from .const import (
    ATTRIBUTION,
    COLLECTOR,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
    DOMAIN,
    MODEL_NAME,
    SHORT_ATTRIBUTION,
)
from .entry_settings import (
    NOW_LATER_FORECAST_KEYS,
    WARNING_DESCRIPTIONS,
    configured_forecast_descriptions,
    configured_observation_descriptions,
    entry_setting,
    synthetic_cap_enabled,
)
from .entry_settings import (
    warnings_basename as resolve_warnings_basename,
)
from .PyBoM.mapping_utils import format_uv_category
from .PyBoM.new_collector import NewApiCollector

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add sensors for passed config_entry in HA."""
    hass_data = hass.data[DOMAIN][config_entry.entry_id]

    new_entities = []
    create_observations = entry_setting(config_entry, CONF_OBSERVATIONS_CREATE)
    create_forecasts = entry_setting(config_entry, CONF_FORECASTS_CREATE)
    create_warnings = entry_setting(config_entry, CONF_WARNINGS_CREATE)

    if create_observations is True:
        observation_basename = entry_setting(config_entry, CONF_OBSERVATIONS_BASENAME)
        for description in configured_observation_descriptions(config_entry):
            new_entities.append(
                ObservationSensor(
                    hass_data,
                    observation_basename,
                    description.key,
                    description,
                )
            )

    if create_forecasts is True:
        forecast_basename = entry_setting(config_entry, CONF_FORECASTS_BASENAME)
        forecast_days = entry_setting(config_entry, CONF_FORECASTS_DAYS, 0) or 0
        forecast_descriptions = configured_forecast_descriptions(config_entry)

        for day in range(forecast_days + 1):
            for description in forecast_descriptions:
                if description.key in NOW_LATER_FORECAST_KEYS:
                    if day == 0:
                        new_entities.append(
                            NowLaterSensor(
                                hass_data,
                                forecast_basename,
                                description.key,
                                description,
                            )
                        )
                else:
                    new_entities.append(
                        ForecastSensor(
                            hass_data,
                            forecast_basename,
                            day,
                            description.key,
                            description,
                        )
                    )

    if create_warnings is True:
        warnings_basename = resolve_warnings_basename(config_entry)
        warning_description = WARNING_DESCRIPTIONS.get("warnings")

        if warnings_basename is not None and warning_description is not None:
            new_entities.append(
                WarningsSensor(
                    hass_data,
                    warnings_basename,
                    "warnings",
                    warning_description,
                )
            )

    if synthetic_cap_enabled(config_entry):
        basename = resolve_warnings_basename(config_entry)
        if basename is not None:
            new_entities.append(SyntheticCapAlertsSensor(hass_data, basename))

    if new_entities:
        async_add_entities(new_entities, update_before_add=False)


class SensorBase(CoordinatorEntity[BomDataUpdateCoordinator], SensorEntity):
    """Base representation of a BOM Sensor."""

    _deduplicate_response_timestamp: bool = True

    def __init__(
        self,
        hass_data,
        location_name,
        sensor_name,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(hass_data[COORDINATOR])
        self.collector: NewApiCollector = hass_data[COLLECTOR]
        self.coordinator: BomDataUpdateCoordinator = hass_data[COORDINATOR]
        self.location_name: str = location_name
        self.sensor_name: str = sensor_name
        self.current_state: Any = None
        self.entity_description = description
        self._last_state_signature = None

        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, f"{self.location_name}")},
            manufacturer=SHORT_ATTRIBUTION,
            model=MODEL_NAME,
            name=self.location_name,
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe through the coordinator and publish the initial state."""
        await super().async_added_to_hass()
        self._update_callback()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write state only when the coordinator snapshot changes."""
        self._update_callback()

    @callback
    def _update_callback(self) -> None:
        state = self.state
        attributes = deepcopy(dict(self.extra_state_attributes or {}))
        if self._deduplicate_response_timestamp:
            attributes.pop("response_timestamp", None)
        signature = (self.available, state, attributes)
        if signature == self._last_state_signature:
            return
        self._last_state_signature = signature
        self.async_write_ha_state()

    @property
    def should_poll(self) -> bool:
        """Entities do not individually poll."""
        return False

    @property
    def available(self) -> bool:
        """Only report sensor values from a successful refresh."""
        return (
            self.coordinator.last_update_success and self.collector.last_update_success
        )


class ObservationSensor(SensorBase):
    """Representation of a BOM Observation Sensor."""

    def __init__(
        self,
        hass_data,
        location_name,
        sensor_name,
        description: SensorEntityDescription,
    ):
        """Initialize the sensor."""
        super().__init__(hass_data, location_name, sensor_name, description)

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return f"{self.location_name}_{self.sensor_name}"

    @property
    def native_value(self):
        """Return the BoM reading in its native unit for HA to convert."""
        observations = (self.collector.observations_data or {}).get("data") or {}
        if self.sensor_name == "dew_point":
            return calculate_dew_point(
                observations.get("temp"), observations.get("humidity")
            )
        value = observations.get(self.sensor_name)
        if self.sensor_name in ("max_temp", "min_temp"):
            value = value.get("value") if isinstance(value, dict) else None
        return _numeric_sensor_value(value, self.native_unit_of_measurement)

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = {}

        if self.collector.locations_data is None:
            raise RuntimeError("BoM place details are not loaded")
        tzinfo = zoneinfo.ZoneInfo(self.collector.locations_data["data"]["timezone"])
        for key in self.collector.observations_data["metadata"]:
            try:
                attr[key] = (
                    iso8601.parse_date(
                        self.collector.observations_data["metadata"][key]
                    )
                    .astimezone(tzinfo)
                    .isoformat()
                )
            except iso8601.ParseError:
                attr[key] = self.collector.observations_data["metadata"][key]

        station = self.collector.observations_data["data"].get("station")
        if isinstance(station, dict):
            attr.update(station)
        attr[ATTR_ATTRIBUTION] = ATTRIBUTION

        # Only proceed for max_temp or min_temp
        if self.sensor_name not in ("max_temp", "min_temp"):
            return attr

        # Get data safely
        data = self.collector.observations_data.get("data")
        if not data:
            return attr

        # Get sensor data safely
        sensor_data = data.get(self.sensor_name)
        if not sensor_data:
            return attr

        # Get time safely
        time_str = sensor_data.get("time")
        if not time_str:
            return attr

        # We have all required data, now add the time_observed attribute
        attr["time_observed"] = (
            iso8601.parse_date(time_str).astimezone(tzinfo).isoformat()
        )
        return attr

    @property
    def name(self):
        """Return the name of the sensor."""
        # capwords rather than title() so "9am" is not rendered as "9Am"
        return f"{self.location_name} {string.capwords(self.sensor_name.replace('_', ' '))}"


class ForecastSensor(SensorBase):
    """Representation of a BOM Forecast Sensor."""

    def __init__(
        self,
        hass_data,
        location_name,
        day,
        sensor_name,
        description: SensorEntityDescription,
    ):
        """Initialize the sensor."""
        self.day = day
        super().__init__(hass_data, location_name, sensor_name, description)

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return f"{self.location_name}_{self.day}_{self.sensor_name}"

    @property
    def native_value(self):
        """Return the computed native forecast value for the selected day."""
        forecasts = (self.collector.daily_forecasts_data or {}).get("data") or []
        if (
            not isinstance(forecasts, list)
            or not 0 <= self.day < len(forecasts)
            or not isinstance(forecasts[self.day], dict)
        ):
            return None

        forecast = forecasts[self.day]
        if self.device_class == SensorDeviceClass.TIMESTAMP:
            value = forecast.get(self.entity_description.key)
            if not isinstance(value, str) or not value:
                return None
            try:
                timestamp = iso8601.parse_date(value)
            except iso8601.ParseError:
                return None
            if self.collector.locations_data is None:
                raise RuntimeError("BoM place details are not loaded")
            tzinfo = zoneinfo.ZoneInfo(
                self.collector.locations_data["data"]["timezone"]
            )
            return timestamp.astimezone(tzinfo)

        if self.sensor_name == "uv_forecast":
            category = forecast.get("uv_category")
            if category is None or "uv_start_time" not in forecast:
                return None
            category = format_uv_category(category)
            max_index = forecast.get("uv_max_index")
            start = forecast.get("uv_start_time")
            end = forecast.get("uv_end_time")
            if start is None:
                return (
                    "Sun protection not required, UV Index predicted to reach "
                    f"{max_index} [{category}]"
                )
            if end is None:
                # BOM occasionally sends a start time without an end time.
                return None
            if self.collector.locations_data is None:
                raise RuntimeError("BoM place details are not loaded")
            local = zoneinfo.ZoneInfo(self.collector.locations_data["data"]["timezone"])
            try:
                start_time = (
                    datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
                    .replace(tzinfo=UTC)
                    .astimezone(local)
                )
                end_time = (
                    datetime.strptime(end, "%Y-%m-%dT%H:%M:%SZ")
                    .replace(tzinfo=UTC)
                    .astimezone(local)
                )
            except (TypeError, ValueError):
                return None
            return (
                f"Sun protection recommended from {start_time.strftime('%-I:%M%p').lower()} to "
                f"{end_time.strftime('%-I:%M%p').lower()}, UV Index predicted to reach "
                f"{max_index} [{category}]"
            )

        value = forecast.get(self.entity_description.key)
        if isinstance(value, str) and len(value) > 251:
            value = value[:251] + "..."
        if self.sensor_name == "uv_category" and value is not None:
            value = format_uv_category(value)
        self.current_state = value
        return _numeric_sensor_value(value, self.native_unit_of_measurement)

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = {}

        # If there is no data for this day, do not add attributes for this day.
        if self.day < len(self.collector.daily_forecasts_data["data"]):
            if self.collector.locations_data is None:
                raise RuntimeError("BoM place details are not loaded")
            tzinfo = zoneinfo.ZoneInfo(
                self.collector.locations_data["data"]["timezone"]
            )
            for key in self.collector.daily_forecasts_data["metadata"]:
                try:
                    attr[key] = (
                        iso8601.parse_date(
                            self.collector.daily_forecasts_data["metadata"][key]
                        )
                        .astimezone(tzinfo)
                        .isoformat()
                    )
                except iso8601.ParseError:
                    attr[key] = self.collector.daily_forecasts_data["metadata"][key]
            attr[ATTR_ATTRIBUTION] = ATTRIBUTION
            attr[ATTR_DATE] = (
                iso8601.parse_date(
                    self.collector.daily_forecasts_data["data"][self.day]["date"]
                )
                .astimezone(tzinfo)
                .isoformat()
            )
            forecast = self.collector.daily_forecasts_data["data"][self.day]
            fire_danger_category = forecast.get("fire_danger_category")
            if (
                self.sensor_name == "fire_danger"
                and forecast.get("fire_danger") is not None
                and isinstance(fire_danger_category, dict)
                and fire_danger_category.get("default_colour")
            ):
                attr["color_fill"] = fire_danger_category["default_colour"]
                attr["color_text"] = (
                    "#ffffff"
                    if fire_danger_category.get("text") == "Catastrophic"
                    else "#000000"
                )
            if self.sensor_name.startswith("extended"):
                attr[ATTR_STATE] = self.collector.daily_forecasts_data["data"][
                    self.day
                ]["extended_text"]
        return attr

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()} {self.day}"


class WarningsSensor(SensorBase):
    """Representation of a BOM Warnings Sensor."""

    _deduplicate_response_timestamp = False

    def __init__(
        self,
        hass_data,
        location_name,
        sensor_name,
        description: SensorEntityDescription,
    ):
        """Initialize the sensor."""
        super().__init__(hass_data, location_name, sensor_name, description)

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return f"{self.location_name}_{self.sensor_name}"

    @property
    def available(self) -> bool:
        """Do not present stale warnings after an invalid response."""
        return super().available and self.collector.warnings_update_success

    @property
    def native_value(self):
        """Return the count from the authoritative warning list."""
        warnings = (self.collector.warnings_data or {}).get("data")
        return len(warnings) if isinstance(warnings, list) else None

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = dict(self.collector.warnings_data["metadata"])
        attr[ATTR_ATTRIBUTION] = ATTRIBUTION
        attr["warnings"] = self.collector.warnings_data["data"]
        return attr

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()}"


class SyntheticCapAlertsSensor(SensorBase):
    """Optional locally derived alert count and flat alert records."""

    def __init__(self, hass_data, basename: str) -> None:
        """Share the warning device and coordinator snapshot."""
        super().__init__(
            hass_data,
            basename,
            "synthetic_cap_alerts",
            SensorEntityDescription(key="synthetic_cap_alerts", icon="mdi:alert"),
        )
        self._attr_unique_id = f"{basename}_synthetic_cap_alerts"
        self._attr_name = f"{basename} Synthetic-CAP Alerts"

    @property
    def available(self) -> bool:
        """Distinguish failed or missing snapshots from a valid empty list."""
        return (
            super().available
            and self.collector.warnings_update_success
            and self.coordinator.synthetic_cap_snapshot is not None
        )

    @property
    def native_value(self) -> int | None:
        """Count active records, not distinct product identifiers."""
        snapshot = self.coordinator.synthetic_cap_snapshot
        return len(snapshot) if self.available and snapshot is not None else None

    async def async_update(self) -> None:
        """Manual updates must refresh the coordinator, not just the collector."""
        await self.coordinator.async_request_refresh()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Publish an independent copy, never stale alert records on failure."""
        attributes: dict[str, Any] = {
            ATTR_ATTRIBUTION: ATTRIBUTION,
            "schema_version": "1.0",
            "cap_version": "1.2",
            "synthetic": True,
            "derived": True,
            "source_format": "bom_api",
        }
        if self.available:
            attributes["alerts"] = deepcopy(self.coordinator.synthetic_cap_snapshot)
        return attributes


class NowLaterSensor(SensorBase):
    """Representation of a BOM Forecast Sensor."""

    def __init__(
        self,
        hass_data,
        location_name,
        sensor_name,
        description: SensorEntityDescription,
    ):
        """Initialize the sensor."""
        super().__init__(hass_data, location_name, sensor_name, description)

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return f"{self.location_name}_{self.sensor_name}"

    @property
    def native_value(self):
        """Return the now/later field from today's forecast in its native unit."""
        forecasts = (self.collector.daily_forecasts_data or {}).get("data") or []
        if not forecasts or not isinstance(forecasts[0], dict):
            return None
        return _numeric_sensor_value(
            forecasts[0].get(self.sensor_name), self.native_unit_of_measurement
        )

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = dict(self.collector.daily_forecasts_data["metadata"])
        attr[ATTR_ATTRIBUTION] = ATTRIBUTION
        return attr

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()}"


def _numeric_sensor_value(value, native_unit):
    """Exclude invalid readings for sensors declared with numerical units."""
    if native_unit is not None and (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return value


def calculate_dew_point(temperature, humidity):
    """Calculate the dew point in Celsius from a valid temperature and humidity."""
    if (
        isinstance(temperature, bool)
        or not isinstance(temperature, (int, float))
        or not math.isfinite(temperature)
        or temperature <= -237.7
        or isinstance(humidity, bool)
        or not isinstance(humidity, (int, float))
        or not math.isfinite(humidity)
        or not 0 < humidity <= 100
    ):
        return None
    a, b = 17.27, 237.7  # Tetens equation constants
    relative_humidity = humidity / 100.0
    if relative_humidity <= 0:
        return None
    saturation_factor = ((a * temperature) / (b + temperature)) + math.log(
        relative_humidity
    )
    if not math.isfinite(saturation_factor) or saturation_factor == a:
        return None
    dew_point = (b * saturation_factor) / (a - saturation_factor)
    return round(dew_point, 1) if math.isfinite(dew_point) else None
