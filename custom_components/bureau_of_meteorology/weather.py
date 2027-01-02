"""Platform for sensor integration."""

from __future__ import annotations

import asyncio
import logging
import zoneinfo
from copy import deepcopy
from datetime import UTC, datetime

import iso8601
from homeassistant.components.weather import (
    Forecast,
    WeatherEntity,
    WeatherEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BomDataUpdateCoordinator
from .conditions import resolve_current_weather
from .const import (
    ATTRIBUTION,
    COLLECTOR,
    COORDINATOR,
    DOMAIN,
    MODEL_NAME,
    SHORT_ATTRIBUTION,
)
from .entry_settings import weather_name
from .PyBoM.new_collector import NewApiCollector
from .PyBoM.weather_mapping import resolve_weather
from .weather_deprecation import (
    WEATHER_IDENTITY,
    async_setup_hourly_deprecation,
    async_weather_unique_ids,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add combined weather and existing compatibility entities."""
    hass_data = hass.data[DOMAIN][config_entry.entry_id]
    location_name = weather_name(config_entry)
    daily_id, hourly_id = async_weather_unique_ids(er.async_get(hass), config_entry)
    hass_data[WEATHER_IDENTITY] = daily_id
    new_entities: list[WeatherBase] = [
        WeatherDaily(hass_data, location_name, identity_name=daily_id)
    ]
    if hourly_id is not None:
        new_entities.append(
            WeatherHourly(hass_data, location_name, identity_name=daily_id)
        )
    async_setup_hourly_deprecation(hass, config_entry, daily_id, hourly_id)
    async_add_entities(new_entities, update_before_add=False)


class WeatherBase(WeatherEntity):
    """Base representation of a BOM weather entity."""

    def __init__(
        self, hass_data, location_name, *, identity_name: str | None = None
    ) -> None:
        """Initialize the sensor."""
        self.collector: NewApiCollector = hass_data[COLLECTOR]
        self.coordinator: BomDataUpdateCoordinator = hass_data[COORDINATOR]
        self.location_name: str = location_name
        self._identity_name = location_name if identity_name is None else identity_name
        self._last_state_signature = None
        self._forecast_update: asyncio.Task[None] | None = None
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, self._identity_name)},
            manufacturer=SHORT_ATTRIBUTION,
            model=MODEL_NAME,
            name=self.location_name,
        )

    async def async_added_to_hass(self) -> None:
        """Set up a listener and load data."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )
        self.async_on_remove(self._cancel_forecast_update)
        self._update_callback()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Push forecasts even if the current conditions have not changed."""
        self._update_callback()
        self._cancel_forecast_update()
        if self.available:
            self._forecast_update = self.hass.async_create_task(
                self.async_update_listeners(None)
            )

    @callback
    def _cancel_forecast_update(self) -> None:
        """Do not deliver a queued forecast after removal or a newer refresh."""
        if self._forecast_update is not None:
            self._forecast_update.cancel()
            self._forecast_update = None

    async def async_forecast_daily(self) -> list[Forecast]:
        if self.collector.locations_data is None:
            raise RuntimeError("BoM place details are not loaded")
        tzinfo = zoneinfo.ZoneInfo(self.collector.locations_data["data"]["timezone"])
        return [
            Forecast(
                datetime=iso8601.parse_date(data["date"])
                .astimezone(tzinfo)
                .replace(tzinfo=None)
                .isoformat(),
                native_temperature=data["temp_max"],
                condition=resolve_weather(data["icon_descriptor"]).condition,
                native_templow=data["temp_min"],
                native_precipitation=data["rain_amount_max"],
                precipitation_probability=data["rain_chance"],
            )
            for data in self.collector.daily_forecasts_data["data"]
        ]

    async def async_forecast_hourly(self) -> list[Forecast]:
        if self.collector.locations_data is None:
            raise RuntimeError("BoM place details are not loaded")
        tzinfo = zoneinfo.ZoneInfo(self.collector.locations_data["data"]["timezone"])
        hourly_data = list(self.collector.hourly_forecasts_data["data"])
        forecast_fields = (
            "temp",
            "icon_descriptor",
            "rain_amount_min",
            "rain_amount_max",
            "rain_chance",
            "wind_direction",
            "wind_speed_kilometre",
            "wind_gust_speed_kilometre",
            "relative_humidity",
            "uv",
        )
        while hourly_data and all(
            hourly_data[-1].get(field) is None for field in forecast_fields
        ):
            hourly_data.pop()
        return [
            Forecast(
                datetime=iso8601.parse_date(data["time"])
                .astimezone(tzinfo)
                .replace(tzinfo=None)
                .isoformat(),
                native_temperature=data["temp"],
                condition=resolve_weather(data["icon_descriptor"]).condition,
                native_precipitation=data["rain_amount_max"],
                precipitation_probability=data["rain_chance"],
                wind_bearing=data["wind_direction"],
                native_wind_speed=data["wind_speed_kilometre"],
                native_wind_gust_speed=data["wind_gust_speed_kilometre"],
                humidity=data["relative_humidity"],
                uv_index=data["uv"],
                is_daytime=None if data["is_night"] is None else not data["is_night"],
            )
            for data in hourly_data
        ]

    @property
    def supported_features(self) -> WeatherEntityFeature:
        """Support both daily and hourly forecasts."""
        return (
            WeatherEntityFeature.FORECAST_DAILY | WeatherEntityFeature.FORECAST_HOURLY
        )

    @callback
    def _update_callback(self) -> None:
        """Load data from integration."""
        available = self.available
        state = self.state
        attributes = deepcopy(self.extra_state_attributes or {})
        attributes.pop("response_timestamp", None)
        weather_attributes = deepcopy(self.state_attributes) if available else None
        signature = (available, state, self.icon, weather_attributes, attributes)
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
        """Do not publish retained observations after a failed refresh."""
        return (
            self.coordinator.last_update_success and self.collector.last_update_success
        )

    @property
    def native_temperature(self):
        """Return the platform temperature."""
        return self.collector.observations_data["data"]["temp"]

    @property
    def native_apparent_temperature(self):
        """Return the observed feels-like temperature in Celsius."""
        return self.collector.observations_data["data"].get("temp_feels_like")

    @property
    def native_dew_point(self):
        """Return the BOM-supplied dew point in Celsius."""
        return self.collector.observations_data["data"].get("weather_dew_point")

    @property
    def native_pressure(self):
        """Return mean sea level pressure in hPa."""
        return self.collector.observations_data["data"].get("pressure_msl")

    @property
    def native_pressure_unit(self):
        """Return the native pressure unit."""
        return UnitOfPressure.HPA

    @property
    def native_visibility(self):
        """Return horizontal visibility in kilometres."""
        return self.collector.observations_data["data"].get("visibility_kilometre")

    @property
    def native_visibility_unit(self):
        """Return the native visibility unit."""
        return UnitOfLength.KILOMETERS

    @property
    def native_wind_gust_speed(self):
        """Return current gust speed, not the maximum gust fallback."""
        return self.collector.observations_data["data"].get(
            "current_gust_speed_kilometre"
        )

    @property
    def icon(self):
        """Return the icon."""
        presentation, _, _ = self._current_condition()
        return presentation.icon

    @property
    def native_temperature_unit(self):
        """Return the unit of measurement."""
        return UnitOfTemperature.CELSIUS

    @property
    def humidity(self):
        """Return the humidity."""
        return self.collector.observations_data["data"]["humidity"]

    @property
    def native_wind_speed(self):
        """Return the wind speed."""
        return self.collector.observations_data["data"]["wind_speed_kilometre"]

    @property
    def native_wind_speed_unit(self):
        """Return the unit of measurement for wind speed."""
        return UnitOfSpeed.KILOMETERS_PER_HOUR

    @property
    def wind_bearing(self):
        """Return the wind bearing."""
        return self.collector.observations_data["data"]["wind_direction"]

    @property
    def attribution(self):
        """Return the attribution."""
        return ATTRIBUTION

    @property
    def condition(self):
        """Return the current condition."""
        presentation, _, _ = self._current_condition()
        return presentation.condition

    def _current_condition(self):
        """Select current weather and calculate daylight at the actual instant."""
        return resolve_current_weather(
            self.collector.daily_forecasts_data,
            self.collector.hourly_forecasts_data,
            self.collector._cache,
            (self.collector.locations_data or {}).get("data", {}).get("timezone"),
            datetime.now(UTC),
        )

    @property
    def extra_state_attributes(self):
        """Make a fallback or missing condition visible to dashboards and users."""
        _, source, is_daytime = self._current_condition()
        return {"condition_source": source, "is_daytime": is_daytime}

    async def async_update(self):
        await self.coordinator.async_refresh()


class WeatherDaily(WeatherBase):
    """Combined weather entity retaining the legacy daily unique ID."""

    @property
    def name(self):
        """Return the name."""
        return self.location_name

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return self._identity_name


class WeatherHourly(WeatherBase):
    """Deprecated hourly-only entity retained for existing installations."""

    async def async_forecast_daily(self) -> list[Forecast]:
        # Don't implement this feature for this entity
        raise NotImplementedError

    @property
    def supported_features(self):
        return WeatherEntityFeature.FORECAST_HOURLY

    @property
    def name(self):
        """Return the name."""
        return self.location_name + " Hourly"

    @property
    def unique_id(self):
        """Return Unique ID string."""
        return f"{self._identity_name}_hourly"
