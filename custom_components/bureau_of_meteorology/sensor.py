"""Platform for sensor integration."""

import logging
import math  # Required for calculated observations (e.g dew point)
import string
import zoneinfo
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
from .cap_warnings import active_warnings
from .const import (
    ATTR_API_NON_NOW_LABEL,
    ATTR_API_NON_TEMP_NOW,
    ATTR_API_NOW_LATER_LABEL,
    ATTR_API_NOW_TEMP_LATER,
    ATTRIBUTION,
    COLLECTOR,
    CONF_ACTIVE_WARNINGS_CREATE,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_OBSERVATIONS_MONITORED,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
    DOMAIN,
    FORECAST_SENSOR_TYPES,
    MODEL_NAME,
    OBSERVATION_SENSOR_TYPES,
    SHORT_ATTRIBUTION,
    WARNING_SENSOR_TYPES,
)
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
    create_observations = config_entry.options.get(
        CONF_OBSERVATIONS_CREATE, config_entry.data.get(CONF_OBSERVATIONS_CREATE)
    )
    create_forecasts = config_entry.options.get(
        CONF_FORECASTS_CREATE, config_entry.data.get(CONF_FORECASTS_CREATE)
    )
    create_warnings = config_entry.options.get(
        CONF_WARNINGS_CREATE, config_entry.data.get(CONF_WARNINGS_CREATE)
    )

    if create_observations is True:
        observation_basename = config_entry.options.get(
            CONF_OBSERVATIONS_BASENAME,
            config_entry.data.get(CONF_OBSERVATIONS_BASENAME),
        )
        observations = config_entry.options.get(
            CONF_OBSERVATIONS_MONITORED,
            config_entry.data.get(CONF_OBSERVATIONS_MONITORED, None),
        )

        for observation in observations:
            new_entities.append(
                ObservationSensor(
                    hass_data,
                    observation_basename,
                    observation,
                    next(
                        description
                        for description in OBSERVATION_SENSOR_TYPES
                        if description.key == observation
                    ),
                )
            )

    if create_forecasts is True:
        forecast_basename = config_entry.options.get(
            CONF_FORECASTS_BASENAME, config_entry.data.get(CONF_FORECASTS_BASENAME)
        )
        forecast_days = config_entry.options.get(
            CONF_FORECASTS_DAYS, config_entry.data.get(CONF_FORECASTS_DAYS)
        )
        forecasts_monitored = config_entry.options.get(
            CONF_FORECASTS_MONITORED, config_entry.data.get(CONF_FORECASTS_MONITORED)
        )

        for day in range(forecast_days + 1):
            for forecast in forecasts_monitored:
                if forecast in [
                    ATTR_API_NON_NOW_LABEL,
                    ATTR_API_NON_TEMP_NOW,
                    ATTR_API_NOW_LATER_LABEL,
                    ATTR_API_NOW_TEMP_LATER,
                ]:
                    if day == 0:
                        new_entities.append(
                            NowLaterSensor(
                                hass_data,
                                forecast_basename,
                                forecast,
                                next(
                                    description
                                    for description in FORECAST_SENSOR_TYPES
                                    if description.key == forecast
                                ),
                            )
                        )
                else:
                    new_entities.append(
                        ForecastSensor(
                            hass_data,
                            forecast_basename,
                            day,
                            forecast,
                            next(
                                description
                                for description in FORECAST_SENSOR_TYPES
                                if description.key == forecast
                            ),
                        )
                    )

    if create_warnings is True:
        warnings_basename = config_entry.options.get(
            CONF_WARNINGS_BASENAME,
            config_entry.data.get(
                CONF_WARNINGS_BASENAME,
                config_entry.options.get(
                    CONF_FORECASTS_BASENAME,
                    config_entry.data.get(CONF_FORECASTS_BASENAME, None),
                ),
            ),
        )

        if warnings_basename is not None:
            new_entities.append(
                WarningsSensor(
                    hass_data,
                    warnings_basename,
                    "warnings",
                    next(
                        description
                        for description in WARNING_SENSOR_TYPES
                        if description.key == "warnings"
                    ),
                )
            )

        # CAP-derived entities use the forecast location, not the observation station.
        # They are created once per entry, independently of the daily forecast loop.
        if (
            config_entry.options.get(
                CONF_ACTIVE_WARNINGS_CREATE,
                config_entry.data.get(CONF_ACTIVE_WARNINGS_CREATE, False),
            )
            is True
        ):
            cap_basename = (
                config_entry.options.get(
                    CONF_FORECASTS_BASENAME,
                    config_entry.data.get(CONF_FORECASTS_BASENAME),
                )
                or warnings_basename
            )
            if cap_basename:
                new_entities.append(
                    ActiveWarningsSensor(
                        hass_data,
                        cap_basename,
                        "active_warnings",
                        SensorEntityDescription(
                            key="active_warnings", name="Active Warnings"
                        ),
                    )
                )

    if new_entities:
        async_add_entities(new_entities, update_before_add=False)


class SensorBase(CoordinatorEntity[BomDataUpdateCoordinator], SensorEntity):
    """Base representation of a BOM Sensor."""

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

        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, f"{self.location_name}")},
            manufacturer=SHORT_ATTRIBUTION,
            model=MODEL_NAME,
            name=self.location_name,
        )

    async def async_added_to_hass(self) -> None:
        """Set up a listener and load data."""
        self.async_on_remove(self.coordinator.async_add_listener(self._update_callback))
        self._update_callback()

    @callback
    def _update_callback(self) -> None:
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

    async def async_update(self):
        """Refresh the data on the collector object."""
        await self.collector.async_update()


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
        """Return the state of the device."""
        return (self.coordinator.data or {}).get(self.entity_description.key)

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
    def state(self):
        """Return the state of the sensor."""
        if self.sensor_name == "dew_point":
            temperature = self.collector.observations_data["data"]["temp"]
            humidity = self.collector.observations_data["data"]["humidity"]
            if temperature is not None and humidity is not None:
                return calculate_dew_point(temperature, humidity)
            else:
                return None
        else:
            if self.sensor_name in self.collector.observations_data["data"]:
                if (
                    self.collector.observations_data["data"][self.sensor_name]
                    is not None
                ):
                    if self.sensor_name == "max_temp" or self.sensor_name == "min_temp":
                        return self.collector.observations_data["data"][
                            self.sensor_name
                        ]["value"]
                    else:
                        return self.collector.observations_data["data"][
                            self.sensor_name
                        ]
            else:
                return "unavailable"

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
        forecasts = self.collector.daily_forecasts_data["data"]
        if self.day >= len(forecasts):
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
            category = category.replace("veryhigh", "very high").title()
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
            value = value.replace("veryhigh", "very high").title()
        self.current_state = value
        return value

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
            if (
                self.sensor_name == "fire_danger"
                and self.current_state is not None
                and self.collector.daily_forecasts_data["data"][self.day][
                    "fire_danger_category"
                ]["default_colour"]
            ):
                fire_danger_category = self.collector.daily_forecasts_data["data"][
                    self.day
                ]["fire_danger_category"]
                attr["color_fill"] = fire_danger_category["default_colour"]
                attr["color_text"] = (
                    "#ffffff"
                    if fire_danger_category["text"] == "Catastrophic"
                    else "#000000"
                )
            if self.sensor_name.startswith("extended"):
                attr[ATTR_STATE] = self.collector.daily_forecasts_data["data"][
                    self.day
                ]["extended_text"]
        return attr

    @property
    def state(self):
        """Return the native value in its existing state representation."""
        value = self.native_value
        if isinstance(value, datetime):
            return value.isoformat()
        return value

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()} {self.day}"


class WarningsSensor(SensorBase):
    """Representation of a BOM Warnings Sensor."""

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
        """Return the state of the device."""
        return (self.coordinator.data or {}).get(self.entity_description.key)

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = self.collector.warnings_data["metadata"]
        attr[ATTR_ATTRIBUTION] = ATTRIBUTION
        attr["warnings"] = self.collector.warnings_data["data"]
        return attr

    @property
    def state(self):
        """Return the state of the sensor."""
        # If there is no data for this day, return state as 'None'.
        return len(self.collector.warnings_data["data"])

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()}"


class ActiveWarningsSensor(SensorBase):
    """Optional prioritised warnings sensor, derived from the existing collector."""

    _attr_icon = "mdi:alert"

    @property
    def unique_id(self):
        return f"{self.location_name}_{self.sensor_name}"

    @property
    def available(self) -> bool:
        return super().available and self.collector.warnings_update_success

    @property
    def native_value(self):
        return len(active_warnings(self.collector.warnings_data.get("data")))

    @property
    def extra_state_attributes(self):
        return {
            ATTR_ATTRIBUTION: ATTRIBUTION,
            "active_warnings": active_warnings(
                self.collector.warnings_data.get("data")
            ),
        }

    @property
    def name(self):
        return f"{self.location_name} Active Warnings"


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
        """Return the state of the device."""
        return (self.coordinator.data or {}).get(self.entity_description.key)

    @property
    def extra_state_attributes(self):
        """Return the state attributes of the sensor."""
        attr = self.collector.daily_forecasts_data["metadata"]
        attr[ATTR_ATTRIBUTION] = ATTRIBUTION
        return attr

    @property
    def state(self):
        """Return the state of the sensor."""
        if not self.collector.daily_forecasts_data["data"]:
            return None
        self.current_state = self.collector.daily_forecasts_data["data"][0][
            self.sensor_name
        ]
        return self.current_state

    @property
    def name(self):
        """Return the name of the sensor."""
        return f"{self.location_name} {self.sensor_name.replace('_', ' ').title()}"


def calculate_dew_point(temperature, humidity):
    """Calculate dew point using temperature and humidity observations"""
    a, b = 17.27, 237.7  # Tetens equation constants
    saturation_factor = ((a * temperature) / (b + temperature)) + math.log(
        humidity / 100.0
    )
    dew_point = (b * saturation_factor) / (a - saturation_factor)
    return round(dew_point, 1)
