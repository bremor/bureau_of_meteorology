"""Config flow for BOM."""

from __future__ import annotations

import logging

import aiohttp
import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant import config_entries, exceptions
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_OBSERVATIONS_MONITORED,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    CONF_PLACE_SEARCH,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
    DOMAIN,
    FORECAST_SENSOR_TYPES,
    OBSERVATION_SENSOR_TYPES,
)
from .PyBoM.api_client import BoMApiError, NewApiClient
from .PyBoM.places import candidate_label, search_places

_LOGGER = logging.getLogger(__name__)


def _station_name(location):
    """Return the selected place's nearest weather station name."""
    nearest = (location.get("location_hierarchy") or {}).get("nearest") or {}
    return nearest.get("name") or location["name"]


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for BOM."""

    VERSION = 3

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> BomOptionsFlow:
        return BomOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        # Voluptuous infers its untyped default parameter as the UNDEFINED sentinel.
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_PLACE_SEARCH,
                    default=getattr(self.hass.config, "location_name", ""),  # pyright: ignore[reportArgumentType]
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self._api_client = NewApiClient(async_get_clientsession(self.hass))
                self._place_candidates = await search_places(
                    self._api_client, user_input[CONF_PLACE_SEARCH]
                )
                if not self._place_candidates:
                    errors["base"] = "bad_location"
                else:
                    self.data = {}
                    return await self.async_step_place()
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                _LOGGER.exception("Unable to search BoM places")
                errors["base"] = "cannot_connect"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_place(self, user_input=None):
        """Handle the canonical place selection."""
        places = {
            candidate["id"]: candidate_label(candidate)
            for candidate in self._place_candidates
        }
        data_schema = vol.Schema({vol.Required(CONF_PLACE_ID): vol.In(places)})
        errors = {}
        if user_input is not None:
            try:
                place_details = await self._api_client.place_details(
                    user_input[CONF_PLACE_ID]
                )
                place = place_details["place"]
                coordinate = place["coordinate"]
                self.data.update(
                    {
                        CONF_PLACE_ID: place["id"],
                        CONF_PLACE_NAME: place["name"],
                        CONF_LATITUDE: coordinate["latitude"],
                        CONF_LONGITUDE: coordinate["longitude"],
                    }
                )
                self.location = place
                return await self.async_step_weather_name()
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                _LOGGER.exception("Unable to load BoM place details")
                errors["base"] = "cannot_connect"
            except (KeyError, TypeError):
                _LOGGER.exception("BoM returned invalid place details")
                errors["base"] = "bad_location"

        return self.async_show_form(
            step_id="place", data_schema=data_schema, errors=errors
        )

    async def async_step_weather_name(self, user_input=None):
        """Handle the locations step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WEATHER_NAME,
                    default=self.location["name"],
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                # Save the user input into self.data so it's retained
                self.data.update(user_input)

                return await self.async_step_sensors_create()

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="weather_name", data_schema=data_schema, errors=errors
        )

    async def async_step_sensors_create(self, user_input=None):
        """Handle the observations step."""
        # Voluptuous infers its untyped default parameter as the UNDEFINED sentinel.
        data_schema = vol.Schema(
            {
                vol.Required(CONF_OBSERVATIONS_CREATE, default=True): bool,  # pyright: ignore[reportArgumentType]
                vol.Required(CONF_FORECASTS_CREATE, default=True): bool,  # pyright: ignore[reportArgumentType]
                vol.Required(CONF_WARNINGS_CREATE, default=True): bool,  # pyright: ignore[reportArgumentType]
            }
        )

        errors = {}
        if user_input is not None:
            try:
                # Save the user input into self.data so it's retained
                self.data.update(user_input)

                # Move onto the next step of the config flow
                if self.data[CONF_OBSERVATIONS_CREATE]:
                    return await self.async_step_observations_monitored()
                elif self.data[CONF_FORECASTS_CREATE]:
                    return await self.async_step_forecasts_monitored()
                elif self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                else:
                    return self.async_create_entry(
                        title=self.location["name"],
                        data=self.data,
                    )

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="sensors_create", data_schema=data_schema, errors=errors
        )

    async def async_step_observations_monitored(self, user_input=None):
        """Handle the observations monitored step."""
        monitored = {}
        for sensor in OBSERVATION_SENSOR_TYPES:
            monitored[sensor.key] = sensor.name

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_OBSERVATIONS_BASENAME,
                    default=_station_name(self.location),
                ): str,
                vol.Required(CONF_OBSERVATIONS_MONITORED): cv.multi_select(monitored),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)

                # Move onto the next step of the config flow
                if self.data[CONF_FORECASTS_CREATE]:
                    return await self.async_step_forecasts_monitored()
                elif self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                else:
                    return self.async_create_entry(
                        title=self.location["name"],
                        data=self.data,
                    )

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="observations_monitored", data_schema=data_schema, errors=errors
        )

    async def async_step_forecasts_monitored(self, user_input=None):
        """Handle the forecasts monitored step."""
        monitored = {}
        for sensor in FORECAST_SENSOR_TYPES:
            monitored[sensor.key] = sensor.name

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_FORECASTS_BASENAME,
                    default=self.location["name"],
                ): str,
                vol.Required(CONF_FORECASTS_MONITORED): cv.multi_select(monitored),
                vol.Required(CONF_FORECASTS_DAYS): vol.All(
                    vol.Coerce(int), vol.Range(0, 7)
                ),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)

                if self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                return self.async_create_entry(
                    title=self.location["name"], data=self.data
                )

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="forecasts_monitored", data_schema=data_schema, errors=errors
        )

    async def async_step_warnings_basename(self, user_input=None):
        """Handle the forecasts monitored step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WARNINGS_BASENAME,
                    default=self.location["name"],
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)
                return self.async_create_entry(
                    title=self.location["name"], data=self.data
                )
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="warnings_basename", data_schema=data_schema, errors=errors
        )


# Entry states where saving options should load the entry. Other states are
# either loaded (the update listener reloads it) or cannot be reloaded.
RELOAD_WHEN_NOT_LOADED = (
    config_entries.ConfigEntryState.NOT_LOADED,
    config_entries.ConfigEntryState.SETUP_ERROR,
    config_entries.ConfigEntryState.SETUP_RETRY,
)


class BomOptionsFlow(config_entries.OptionsFlow):
    """Handle options."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialise the options flow."""
        super().__init__()
        self._config_entry = config_entry
        self.data = {}

    @callback
    def _async_finish(self):
        """Save the options, reloading the entry if it is not loaded.

        The update listener that reloads the entry on option changes is only
        registered after a successful setup. An entry waiting in setup_retry,
        for example for a BoM place to be chosen after migration, would keep
        waiting for its next retry instead of using the new options.
        """
        entry = self._config_entry
        if entry.state in RELOAD_WHEN_NOT_LOADED:
            self.hass.config_entries.async_update_entry(entry, options=self.data)
            # Cancel a pending retry now so it cannot race with the reload.
            entry.async_cancel_retry_setup()
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(entry.entry_id)
            )
        return self.async_create_entry(title=self.location["name"], data=self.data)

    async def async_step_init(self, user_input=None):
        """Handle the initial step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_PLACE_SEARCH,
                    default=self._config_entry.options.get(
                        CONF_PLACE_NAME,
                        self._config_entry.data.get(
                            CONF_PLACE_NAME, self._config_entry.title
                        ),
                    ),
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self._api_client = NewApiClient(async_get_clientsession(self.hass))
                self._place_candidates = await search_places(
                    self._api_client, user_input[CONF_PLACE_SEARCH]
                )
                if not self._place_candidates:
                    errors["base"] = "bad_location"
                else:
                    self.data = {}
                    return await self.async_step_place()
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                _LOGGER.exception("Unable to search BoM places")
                errors["base"] = "cannot_connect"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="init", data_schema=data_schema, errors=errors
        )

    async def async_step_place(self, user_input=None):
        """Handle the canonical place selection."""
        places = {
            candidate["id"]: candidate_label(candidate)
            for candidate in self._place_candidates
        }
        data_schema = vol.Schema({vol.Required(CONF_PLACE_ID): vol.In(places)})
        errors = {}
        if user_input is not None:
            try:
                place_details = await self._api_client.place_details(
                    user_input[CONF_PLACE_ID]
                )
                place = place_details["place"]
                coordinate = place["coordinate"]
                self.data.update(
                    {
                        CONF_PLACE_ID: place["id"],
                        CONF_PLACE_NAME: place["name"],
                        CONF_LATITUDE: coordinate["latitude"],
                        CONF_LONGITUDE: coordinate["longitude"],
                    }
                )
                self.location = place
                return await self.async_step_weather_name()
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                _LOGGER.exception("Unable to load BoM place details")
                errors["base"] = "cannot_connect"
            except (KeyError, TypeError):
                _LOGGER.exception("BoM returned invalid place details")
                errors["base"] = "bad_location"

        return self.async_show_form(
            step_id="place", data_schema=data_schema, errors=errors
        )

    async def async_step_weather_name(self, user_input=None):
        """Handle the locations step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WEATHER_NAME,
                    default=self._config_entry.options.get(
                        CONF_WEATHER_NAME,
                        self._config_entry.data.get(
                            CONF_WEATHER_NAME,
                            self.location["name"],
                        ),
                    ),
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                # Save the user input into self.data so it's retained
                self.data.update(user_input)

                return await self.async_step_sensors_create()

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="weather_name", data_schema=data_schema, errors=errors
        )

    async def async_step_sensors_create(self, user_input=None):
        """Handle the observations step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_OBSERVATIONS_CREATE,
                    default=self._config_entry.options.get(
                        CONF_OBSERVATIONS_CREATE,
                        self._config_entry.data.get(CONF_OBSERVATIONS_CREATE, True),
                    ),
                ): bool,
                vol.Required(
                    CONF_FORECASTS_CREATE,
                    default=self._config_entry.options.get(
                        CONF_FORECASTS_CREATE,
                        self._config_entry.data.get(CONF_FORECASTS_CREATE, True),
                    ),
                ): bool,
                vol.Required(
                    CONF_WARNINGS_CREATE,
                    default=self._config_entry.options.get(
                        CONF_WARNINGS_CREATE,
                        self._config_entry.data.get(CONF_WARNINGS_CREATE, True),
                    ),
                ): bool,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                # Save the user input into self.data so it's retained
                self.data.update(user_input)

                # Move onto the next step of the config flow
                if self.data[CONF_OBSERVATIONS_CREATE]:
                    return await self.async_step_observations_monitored()
                elif self.data[CONF_FORECASTS_CREATE]:
                    return await self.async_step_forecasts_monitored()
                elif self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                else:
                    return self._async_finish()

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="sensors_create", data_schema=data_schema, errors=errors
        )

    async def async_step_observations_monitored(self, user_input=None):
        """Handle the observations monitored step."""
        monitored = {}
        for sensor in OBSERVATION_SENSOR_TYPES:
            monitored[sensor.key] = sensor.name

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_OBSERVATIONS_BASENAME,
                    default=self._config_entry.options.get(
                        CONF_OBSERVATIONS_BASENAME,
                        self._config_entry.data.get(
                            CONF_OBSERVATIONS_BASENAME,
                            _station_name(self.location),
                        ),
                    ),
                ): str,
                vol.Required(
                    CONF_OBSERVATIONS_MONITORED,
                    default=self._config_entry.options.get(
                        CONF_OBSERVATIONS_MONITORED,
                        self._config_entry.data.get(CONF_OBSERVATIONS_MONITORED, None),
                    ),
                ): cv.multi_select(monitored),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)

                # Move onto the next step of the config flow
                if self.data[CONF_FORECASTS_CREATE]:
                    return await self.async_step_forecasts_monitored()
                elif self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                else:
                    return self._async_finish()

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="observations_monitored", data_schema=data_schema, errors=errors
        )

    async def async_step_forecasts_monitored(self, user_input=None):
        """Handle the forecasts monitored step."""
        monitored = {}
        for sensor in FORECAST_SENSOR_TYPES:
            monitored[sensor.key] = sensor.name

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_FORECASTS_BASENAME,
                    default=self._config_entry.options.get(
                        CONF_FORECASTS_BASENAME,
                        self._config_entry.data.get(
                            CONF_FORECASTS_BASENAME,
                            self.location["name"],
                        ),
                    ),
                ): str,
                vol.Required(
                    CONF_FORECASTS_MONITORED,
                    default=self._config_entry.options.get(
                        CONF_FORECASTS_MONITORED,
                        self._config_entry.data.get(CONF_FORECASTS_MONITORED, None),
                    ),
                ): cv.multi_select(monitored),
                vol.Required(
                    CONF_FORECASTS_DAYS,
                    default=self._config_entry.options.get(
                        CONF_FORECASTS_DAYS,
                        self._config_entry.data.get(CONF_FORECASTS_DAYS, 0),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(0, 7)),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)

                if self.data[CONF_WARNINGS_CREATE]:
                    return await self.async_step_warnings_basename()
                return self._async_finish()

            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="forecasts_monitored", data_schema=data_schema, errors=errors
        )

    async def async_step_warnings_basename(self, user_input=None):
        """Handle the forecasts monitored step."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WARNINGS_BASENAME,
                    default=self._config_entry.options.get(
                        CONF_WARNINGS_BASENAME,
                        self._config_entry.data.get(
                            CONF_WARNINGS_BASENAME,
                            self.location["name"],
                        ),
                    ),
                ): str,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)
                return self._async_finish()
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

        # If there is no user input or there were errors, show the form again, including any errors that were found with the input.
        return self.async_show_form(
            step_id="warnings_basename", data_schema=data_schema, errors=errors
        )


class CannotConnect(exceptions.HomeAssistantError):
    """Error to indicate we cannot connect."""
