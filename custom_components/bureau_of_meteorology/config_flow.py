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

from . import saved_location_config
from .const import (
    CONF_FORECAST_LOCATION,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATION_STATION,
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
from .PyBoM.places import (
    candidate_label,
    observation_stations,
    resolve_coordinates,
    search_places,
    valid_coordinates,
)

_LOGGER = logging.getLogger(__name__)


def _station_name(location, station_id="auto"):
    """Return the selected observation station name."""
    nearest = (location.get("location_hierarchy") or {}).get("nearest") or {}
    station = (
        nearest
        if station_id == "auto"
        else observation_stations(location).get(station_id, {})
    )
    return station.get("name") or location["name"]


def _station_choices(location, saved="auto"):
    """Offer automatic selection and the stations returned for this place."""
    choices = {"auto": "Automatic (BoM nearest station)"}
    for station_id, station in observation_stations(location).items():
        label = f"{station.get('name') or station_id} ({station_id})"
        distance = station.get("distance")
        if isinstance(distance, (int, float)):
            label += f" — {distance / 1000:.1f} km"
        choices[station_id] = label
    if saved != "auto" and saved not in choices:
        choices[saved] = f"{saved} (saved station, not currently listed)"
    return choices


class _LocationSelection:
    """Shared location steps for setup and Configure."""

    def _saved_location(self):
        entry = getattr(self, "_config_entry", None)
        return saved_location_config(entry.data, entry.options) if entry else {}

    def _coordinate_defaults(self):
        saved = self._saved_location()
        latitude = saved.get(CONF_LATITUDE)
        longitude = saved.get(CONF_LONGITUDE)
        if not valid_coordinates(latitude, longitude):
            latitude = self.hass.config.latitude
            longitude = self.hass.config.longitude
        return latitude, longitude

    def _location_selection(self, step_id):
        saved = self._saved_location()
        modes = ["place_search", "coordinates", "zone"]
        if saved.get(CONF_PLACE_ID) and valid_coordinates(
            saved.get(CONF_LATITUDE), saved.get(CONF_LONGITUDE)
        ):
            modes.insert(0, "existing")
        self._place_query = saved.get(CONF_PLACE_NAME) or ""
        self.data = {}
        self._api_client = NewApiClient(async_get_clientsession(self.hass))
        return self.async_show_menu(step_id=step_id, menu_options=modes)

    async def async_step_existing(self, user_input=None):
        """Keep the saved place and coordinates without a new search."""
        saved = self._saved_location()
        errors = {}
        try:
            await self._load_place(
                saved[CONF_PLACE_ID], (saved[CONF_LATITUDE], saved[CONF_LONGITUDE])
            )
            if saved.get(CONF_FORECAST_LOCATION):
                self.data[CONF_FORECAST_LOCATION] = saved[CONF_FORECAST_LOCATION]
            return await self.async_step_weather_name()
        except (BoMApiError, aiohttp.ClientError, TimeoutError):
            errors["base"] = "cannot_connect"
        except (KeyError, TypeError, ValueError):
            errors["base"] = "bad_location"
        return self.async_show_form(step_id="existing", errors=errors)

    async def async_step_place_search(self, user_input=None):
        """Search for a named BoM place."""
        errors = {}
        if user_input is not None:
            self._place_query = user_input[CONF_PLACE_SEARCH].strip()
            try:
                if self._place_query:
                    self._place_candidates = await search_places(
                        self._api_client, self._place_query
                    )
                    if self._place_candidates:
                        return await self.async_step_place()
                errors["base"] = "bad_location"
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
        schema = vol.Schema(
            {vol.Required(CONF_PLACE_SEARCH, default=self._place_query): str}
        )
        return self.async_show_form(
            step_id="place_search", data_schema=schema, errors=errors
        )

    async def async_step_coordinates(self, user_input=None):
        """Resolve explicit coordinates directly to a BoM location."""
        latitude, longitude = self._coordinate_defaults()
        errors = {}
        if user_input is not None:
            entered = (user_input.get(CONF_LATITUDE), user_input.get(CONF_LONGITUDE))
            if valid_coordinates(*entered):
                latitude, longitude = entered
                try:
                    await self._resolve_coordinates(latitude, longitude)
                    return await self.async_step_weather_name()
                except (BoMApiError, aiohttp.ClientError, TimeoutError):
                    errors["base"] = "cannot_connect"
                except (KeyError, TypeError, ValueError, AttributeError):
                    errors["base"] = "bad_location"
            else:
                errors["base"] = "bad_coordinates"
        schema = vol.Schema(
            {
                vol.Required(CONF_LATITUDE, default=latitude): vol.Coerce(float),
                vol.Required(CONF_LONGITUDE, default=longitude): vol.Coerce(float),
            }
        )
        return self.async_show_form(
            step_id="coordinates", data_schema=schema, errors=errors
        )

    async def async_step_zone(self, user_input=None):
        """Snapshot the selected zone coordinates; no live location tracking."""
        zones = {
            state.entity_id: state
            for state in self.hass.states.async_all("zone")
            if valid_coordinates(
                state.attributes.get(CONF_LATITUDE),
                state.attributes.get(CONF_LONGITUDE),
            )
        }
        choices = {
            entity_id: f"{state.name} ({entity_id})"
            for entity_id, state in zones.items()
        }
        if not choices:
            return self.async_show_form(step_id="zone", errors={"base": "no_zones"})
        default = "zone.home" if "zone.home" in choices else next(iter(choices))
        errors = {}
        if user_input is not None:
            zone = zones.get(user_input.get("location_zone"))
            if zone is not None:
                default = zone.entity_id
                try:
                    await self._resolve_coordinates(
                        zone.attributes[CONF_LATITUDE], zone.attributes[CONF_LONGITUDE]
                    )
                    return await self.async_step_weather_name()
                except (BoMApiError, aiohttp.ClientError, TimeoutError):
                    errors["base"] = "cannot_connect"
                except (KeyError, TypeError, ValueError, AttributeError):
                    errors["base"] = "bad_location"
            else:
                errors["base"] = "bad_coordinates"
        schema = vol.Schema(
            {vol.Required("location_zone", default=default): vol.In(choices)}
        )
        return self.async_show_form(step_id="zone", data_schema=schema, errors=errors)

    async def _resolve_coordinates(self, latitude, longitude):
        place, override = await resolve_coordinates(
            self._api_client, latitude, longitude
        )
        self._save_place(place, (latitude, longitude))
        if override is not None:
            self.data[CONF_FORECAST_LOCATION] = override

    async def _load_place(self, place_id, coordinates=None):
        details = await self._api_client.place_details(place_id)
        place = details["place"]
        if place["id"] != place_id:
            raise ValueError("Invalid BoM place")
        if coordinates is None:
            coordinate = place["coordinate"]
            coordinates = (coordinate["latitude"], coordinate["longitude"])
        self._save_place(place, coordinates)

    def _save_place(self, place, coordinates):
        if not place["name"] or not valid_coordinates(*coordinates):
            raise ValueError("Invalid BoM place")
        self.data.pop(CONF_FORECAST_LOCATION, None)
        self.data.update(
            {
                CONF_PLACE_ID: place["id"],
                CONF_PLACE_NAME: place["name"],
                CONF_LATITUDE: coordinates[0],
                CONF_LONGITUDE: coordinates[1],
            }
        )
        self.location = place

    async def async_step_place(self, user_input=None):
        """Confirm the canonical place that supplies forecasts and stations."""
        places = {
            candidate["id"]: candidate_label(candidate)
            for candidate in self._place_candidates
        }
        schema = vol.Schema({vol.Required(CONF_PLACE_ID): vol.In(places)})
        errors = {}
        if user_input is not None:
            try:
                place_id = user_input[CONF_PLACE_ID]
                if place_id not in places:
                    raise ValueError("Invalid BoM place selection")
                await self._load_place(place_id)
                return await self.async_step_weather_name()
            except (BoMApiError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            except (KeyError, TypeError, ValueError):
                errors["base"] = "bad_location"
        return self.async_show_form(step_id="place", data_schema=schema, errors=errors)


class ConfigFlow(_LocationSelection, config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for BOM."""

    VERSION = 3

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> BomOptionsFlow:
        return BomOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        """Handle the initial location step."""
        return self._location_selection("user")

    async def async_step_weather_name(self, user_input=None):
        """Handle the locations step."""
        choices = _station_choices(self.location)
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WEATHER_NAME,
                    default=self.location["name"],
                ): str,
                vol.Required(CONF_OBSERVATION_STATION, default="auto"): vol.In(choices),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                station_id = user_input.get(CONF_OBSERVATION_STATION, "auto")
                if station_id not in choices:
                    return self.async_show_form(
                        step_id="weather_name",
                        data_schema=data_schema,
                        errors={CONF_OBSERVATION_STATION: "bad_station"},
                    )
                self.data.update(user_input)
                self.data[CONF_OBSERVATION_STATION] = station_id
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
                    default=_station_name(
                        self.location, self.data.get(CONF_OBSERVATION_STATION, "auto")
                    ),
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


<<<<<<< HEAD
class BomOptionsFlow(_LocationSelection, config_entries.OptionsFlow):
=======
# Entry states where saving options should load the entry. Other states are
# either loaded (the update listener reloads it) or cannot be reloaded.
RELOAD_WHEN_NOT_LOADED = (
    config_entries.ConfigEntryState.NOT_LOADED,
    config_entries.ConfigEntryState.SETUP_ERROR,
    config_entries.ConfigEntryState.SETUP_RETRY,
)


class BomOptionsFlow(config_entries.OptionsFlow):
>>>>>>> upstream/v2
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
        """Handle the existing entry location step."""
        return self._location_selection("init")

    async def async_step_weather_name(self, user_input=None):
        """Handle the locations step."""
        saved_place = self._config_entry.options.get(
            CONF_PLACE_ID, self._config_entry.data.get(CONF_PLACE_ID)
        )
        saved = "auto"
        if self.location.get("id") == saved_place:
            saved = self._config_entry.options.get(
                CONF_OBSERVATION_STATION,
                self._config_entry.data.get(CONF_OBSERVATION_STATION, "auto"),
            )
        choices = _station_choices(self.location, saved)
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
                vol.Required(CONF_OBSERVATION_STATION, default=saved): vol.In(choices),
            }
        )

        errors = {}
        if user_input is not None:
            try:
                station_id = user_input.get(CONF_OBSERVATION_STATION, saved)
                if station_id not in choices:
                    return self.async_show_form(
                        step_id="weather_name",
                        data_schema=data_schema,
                        errors={CONF_OBSERVATION_STATION: "bad_station"},
                    )
                self.data.update(user_input)
                self.data[CONF_OBSERVATION_STATION] = station_id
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
                            _station_name(
                                self.location,
                                self.data.get(CONF_OBSERVATION_STATION, "auto"),
                            ),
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
