"""Config flow for BOM."""

from __future__ import annotations

import logging
import math

import aiohttp
import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant import config_entries, exceptions
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_AUTOMATIC_STATION,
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
    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
    DOMAIN,
    FORECAST_SENSOR_TYPES,
    OBSERVATION_SENSOR_TYPES,
)
from .PyBoM.api_client import PICKER_STATION_FILTER, BoMApiError, NewApiClient
from .PyBoM.observation_stations import (
    normalize_station_id,
    observation_stations,
    validate_observation_stations,
    with_additional_stations,
)
from .PyBoM.places import (
    candidate_label,
    resolve_coordinates,
    search_places,
    select_forecast_location,
    valid_coordinates,
)

_LOGGER = logging.getLogger(__name__)


def _log_connection_error(err: Exception) -> None:
    """Log why a config-flow step reported ``cannot_connect``."""
    _LOGGER.warning("Unable to fetch BoM data: %s", str(err) or type(err).__name__)
    _LOGGER.debug("BoM request failure details", exc_info=err)


def _station_name(location, station_id="auto"):
    """Return the selected observation station name."""
    nearest = (location.get("location_hierarchy") or {}).get("nearest") or {}
    station = (
        nearest
        if station_id == "auto"
        else observation_stations(location).get(station_id, {})
    )
    return station.get("name") or location["name"]


class _LocationSelection:
    """Share location selection and validation between setup and Configure."""

    async def async_step_warning_images(self, user_input=None):
        """Configure image caching only after enrichment is enabled."""
        entry = getattr(self, "_config_entry", None)
        if self.data.get(CONF_WARNING_ENRICHMENT) is True:
            if user_input is None:
                default = False
                if entry is not None:
                    default = (
                        entry.options.get(
                            CONF_WARNING_IMAGE_CACHE,
                            entry.data.get(CONF_WARNING_IMAGE_CACHE, False),
                        )
                        is True
                    )
                return self.async_show_form(
                    step_id="warning_images",
                    data_schema=vol.Schema(
                        {vol.Required(CONF_WARNING_IMAGE_CACHE, default=default): bool}
                    ),
                )
            self.data[CONF_WARNING_IMAGE_CACHE] = (
                user_input.get(CONF_WARNING_IMAGE_CACHE) is True
            )
        else:
            self.data[CONF_WARNING_IMAGE_CACHE] = False
        if entry is not None:
            return self._async_finish()
        return self.async_create_entry(title=self.location["name"], data=self.data)

    def _saved_location(self):
        entry = getattr(self, "_config_entry", None)
        if entry is None:
            return {}
        # Mirror setup's existing complete-location precedence.
        if entry.options.get(CONF_PLACE_ID):
            return entry.options
        if entry.data.get(CONF_PLACE_ID):
            return entry.data
        return {**entry.data, **entry.options}

    def _location_menu(self, step_id):
        saved = self._saved_location()
        modes = ["place_search", "coordinates", "zone"]
        if saved.get(CONF_PLACE_ID) and valid_coordinates(
            saved.get(CONF_LATITUDE), saved.get(CONF_LONGITUDE)
        ):
            modes.insert(0, "existing")
        self.data = {}
        self._place_query = (
            saved.get(CONF_PLACE_NAME)
            or getattr(self.hass.config, "location_name", "")
            or ""
        )
        self._api_client = NewApiClient(async_get_clientsession(self.hass))
        return self.async_show_menu(step_id=step_id, menu_options=modes)

    async def async_step_place_search(self, user_input=None):
        """Search for a named BoM place."""
        errors = {}
        if user_input is not None:
            self._place_query = user_input[CONF_PLACE_SEARCH].strip()
            try:
                self._place_candidates = await search_places(
                    self._api_client, self._place_query
                )
                if self._place_candidates:
                    return await self.async_step_place()
                errors["base"] = "bad_location"
            except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
                _log_connection_error(err)
                errors["base"] = "cannot_connect"
        schema = vol.Schema(
            {vol.Required(CONF_PLACE_SEARCH, default=self._place_query): str}
        )
        return self.async_show_form(
            step_id="place_search", data_schema=schema, errors=errors
        )

    async def async_step_place(self, user_input=None):
        """Confirm a canonical BoM place."""
        choices = {
            candidate["id"]: candidate_label(candidate)
            for candidate in self._place_candidates
        }
        schema = vol.Schema({vol.Required(CONF_PLACE_ID): vol.In(choices)})
        errors = {}
        if user_input is not None:
            try:
                place_id = user_input[CONF_PLACE_ID]
                if place_id not in choices:
                    raise ValueError("Invalid BoM place selection")
                place = await self._load_place(place_id)
                coordinate = place["coordinate"]
                await self._validate_location(
                    place, coordinate["latitude"], coordinate["longitude"]
                )
                return await self.async_step_weather_name()
            except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
                _log_connection_error(err)
                errors["base"] = "cannot_connect"
            except (KeyError, TypeError, ValueError):
                errors["base"] = "bad_location"
        return self.async_show_form(step_id="place", data_schema=schema, errors=errors)

    async def async_step_existing(self, user_input=None):
        """Keep saved coordinates and validate the saved forecast grid."""
        saved = self._saved_location()
        errors = {}
        try:
            place = await self._load_place(saved[CONF_PLACE_ID])
            await self._validate_location(
                place,
                saved[CONF_LATITUDE],
                saved[CONF_LONGITUDE],
                saved_forecast=saved.get(CONF_FORECAST_LOCATION),
            )
            return await self.async_step_weather_name()
        except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
            _log_connection_error(err)
            errors["base"] = "cannot_connect"
        except (KeyError, TypeError, ValueError):
            errors["base"] = "bad_location"
        return self.async_show_form(step_id="existing", errors=errors)

    async def async_step_coordinates(self, user_input=None):
        """Resolve explicitly supplied coordinates."""
        saved = self._saved_location()
        latitude, longitude = saved.get(CONF_LATITUDE), saved.get(CONF_LONGITUDE)
        if not valid_coordinates(latitude, longitude):
            latitude, longitude = self.hass.config.latitude, self.hass.config.longitude
        errors = {}
        if user_input is not None:
            entered = (user_input.get(CONF_LATITUDE), user_input.get(CONF_LONGITUDE))
            if valid_coordinates(*entered):
                latitude, longitude = entered
                try:
                    await self._resolve_coordinates(latitude, longitude)
                    return await self.async_step_weather_name()
                except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
                    _log_connection_error(err)
                    errors["base"] = "cannot_connect"
                except (KeyError, TypeError, ValueError):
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
        """Snapshot a Home Assistant zone rather than tracking it dynamically."""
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
                except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
                    _log_connection_error(err)
                    errors["base"] = "cannot_connect"
                except (KeyError, TypeError, ValueError):
                    errors["base"] = "bad_location"
            else:
                errors["base"] = "bad_coordinates"
        schema = vol.Schema(
            {vol.Required("location_zone", default=default): vol.In(choices)}
        )
        return self.async_show_form(step_id="zone", data_schema=schema, errors=errors)

    async def _load_place(self, place_id):
        details = await self._api_client.place_details(place_id)
        place = details["place"]
        if place["id"] != place_id:
            raise ValueError("Invalid BoM place")
        return place

    async def _resolve_coordinates(self, latitude, longitude):
        place, distance, coordinate_info = await resolve_coordinates(
            self._api_client, latitude, longitude
        )
        await self._validate_location(
            place,
            latitude,
            longitude,
            distance=distance,
            coordinate_info=coordinate_info,
        )

    async def _validate_location(
        self,
        place,
        latitude,
        longitude,
        *,
        distance=None,
        coordinate_info=None,
        saved_forecast=None,
    ):
        """Validate both candidate sets before changing pending flow data."""
        if not isinstance(place.get("name"), str) or not place["name"].strip():
            raise ValueError("Invalid BoM place name")
        if not valid_coordinates(latitude, longitude):
            raise ValueError("Invalid BoM place coordinates")
        if saved_forecast is not None:
            # Keep the saved grid, with the canonical grid as the known 404 fallback.
            forecast = await select_forecast_location(
                self._api_client, saved_forecast, coordinate_info=place
            )
        else:
            forecast = await select_forecast_location(
                self._api_client,
                place,
                distance=distance,
                coordinate_info=coordinate_info,
            )
        automatic_ids = set(observation_stations(place))
        place = await self._with_picker_stations(place)
        candidates = await validate_observation_stations(self._api_client, place)
        if not candidates:
            raise ValueError("No eligible BoM observation station candidates")

        saved = self._saved_location()
        preference = "auto"
        if saved.get(CONF_PLACE_ID) == place["id"]:
            preference = (
                normalize_station_id(saved.get(CONF_OBSERVATION_STATION)) or "auto"
            )
        # Use the original nearest station unless validation excluded it. Prefer
        # an available alternative over an unconfirmed one in that case, and
        # stations from BoM's website list over those only the picker offers.
        nearest = (place.get("location_hierarchy") or {}).get("nearest") or {}
        nearest_id = normalize_station_id(nearest.get("id"))
        automatic = nearest_id
        if nearest_id not in candidates:
            fallbacks = sorted(candidates, key=lambda key: key not in automatic_ids)
            automatic = next(
                (
                    key
                    for key in fallbacks
                    if candidates[key].availability == "available"
                ),
                fallbacks[0],
            )
        self.data.update(
            {
                CONF_PLACE_ID: place["id"],
                CONF_PLACE_NAME: place["name"],
                CONF_LATITUDE: latitude,
                CONF_LONGITUDE: longitude,
                CONF_FORECAST_LOCATION: forecast,
                CONF_AUTOMATIC_STATION: (
                    automatic if automatic != nearest_id else "auto"
                ),
                CONF_OBSERVATION_STATION: preference,
            }
        )
        self.location = place
        self._station_candidates = candidates

    async def _with_picker_stations(self, place):
        """Add the stations BoM's website filter drops, for the manual picker."""
        try:
            details = await self._api_client.place_details(
                place["id"], filter=PICKER_STATION_FILTER
            )
            additional = details["place"]
            if additional["id"] != place["id"]:
                raise ValueError("Invalid BoM place")
        except (
            BoMApiError,
            aiohttp.ClientError,
            TimeoutError,
            KeyError,
            TypeError,
            ValueError,
        ) as err:
            _LOGGER.warning(
                "Unable to fetch unfiltered BoM stations for %s; "
                "offering BoM's filtered list only: %s",
                place["id"],
                str(err) or type(err).__name__,
            )
            return place
        return with_additional_stations(place, additional)

    def _station_choices(self):
        def distance(item):
            value = item[1].station.get("distance")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
            return math.inf

        choices = {"auto": "Automatic (BoM station)"}
        for station_id, candidate in sorted(
            self._station_candidates.items(), key=distance
        ):
            station = candidate.station
            label = f"{station.get('name') or station_id} ({station_id})"
            distance = station.get("distance")
            if isinstance(distance, (int, float)) and not isinstance(distance, bool):
                label += f" — {distance / 1000:.1f} km"
            if candidate.availability == "unusable":
                label += " — no usable observations currently"
            elif candidate.availability == "unconfirmed":
                label += " — availability unconfirmed"
            choices[station_id] = label
        automatic = self.data.get(CONF_AUTOMATIC_STATION, "auto")
        if automatic == "auto":
            nearest = (self.location.get("location_hierarchy") or {}).get(
                "nearest"
            ) or {}
            automatic = normalize_station_id(nearest.get("id"))
        if automatic in self._station_candidates:
            choices["auto"] = f"Automatic — {choices[automatic]}"
        saved = self.data.get(CONF_OBSERVATION_STATION, "auto")
        if saved not in choices:
            choices[saved] = f"{saved} (saved station, unavailable or not listed)"
        return choices

    async def _async_weather_name(self, user_input, weather_name):
        choices = self._station_choices()
        saved = self.data.get(CONF_OBSERVATION_STATION, "auto")
        if user_input is not None:
            weather_name = user_input[CONF_WEATHER_NAME]
        schema = vol.Schema(
            {
                vol.Required(CONF_WEATHER_NAME, default=weather_name): str,
                vol.Required(CONF_OBSERVATION_STATION, default=saved): vol.In(choices),
            }
        )
        errors = {}
        if user_input is not None:
            station = user_input.get(CONF_OBSERVATION_STATION, saved)
            if station in choices:
                self.data[CONF_WEATHER_NAME] = weather_name
                self.data[CONF_OBSERVATION_STATION] = station
                return await self.async_step_sensors_create()
            errors[CONF_OBSERVATION_STATION] = "bad_station"
        return self.async_show_form(
            step_id="weather_name", data_schema=schema, errors=errors
        )

    def _selected_station_name(self):
        station = self.data.get(CONF_OBSERVATION_STATION, "auto")
        if station == "auto":
            station = self.data.get(CONF_AUTOMATIC_STATION, "auto")
        return _station_name(self.location, station)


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
        """Choose how to configure the weather location."""
        return self._location_menu("user")

    async def async_step_weather_name(self, user_input=None):
        """Choose the weather entity name and preferred station."""
        return await self._async_weather_name(user_input, self.location["name"])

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
                if not self.data[CONF_WARNINGS_CREATE]:
                    self.data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = False
                    self.data[CONF_WARNING_ENRICHMENT] = False
                    self.data[CONF_WARNING_IMAGE_CACHE] = False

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
                    default=self._selected_station_name(),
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
        """Configure the warnings sensor and optional extended information."""
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_WARNINGS_BASENAME,
                    default=self.location["name"],
                ): str,
                vol.Required(CONF_WARNING_ENRICHMENT, default=False): bool,  # pyright: ignore[reportArgumentType]
                vol.Required(CONF_SYNTHETIC_CAP_ALERTS_CREATE, default=False): bool,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)
                self.data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = (
                    user_input.get(CONF_SYNTHETIC_CAP_ALERTS_CREATE) is True
                )
                self.data[CONF_WARNING_IMAGE_CACHE] = False
                if self.data.get(CONF_WARNING_ENRICHMENT) is True:
                    return await self.async_step_warning_images()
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


class BomOptionsFlow(_LocationSelection, config_entries.OptionsFlow):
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
        """Choose how to configure the weather location."""
        return self._location_menu("init")

    async def async_step_weather_name(self, user_input=None):
        """Choose the weather entity name and preferred station."""
        name = self._config_entry.options.get(
            CONF_WEATHER_NAME,
            self._config_entry.data.get(CONF_WEATHER_NAME, self.location["name"]),
        )
        return await self._async_weather_name(user_input, name)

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
                if not self.data[CONF_WARNINGS_CREATE]:
                    self.data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = False
                    self.data[CONF_WARNING_ENRICHMENT] = False
                    self.data[CONF_WARNING_IMAGE_CACHE] = False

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
                            self._selected_station_name(),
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
        """Configure the warnings sensor and optional extended information."""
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
                vol.Required(
                    CONF_WARNING_ENRICHMENT,
                    default=self._config_entry.options.get(
                        CONF_WARNING_ENRICHMENT,
                        self._config_entry.data.get(CONF_WARNING_ENRICHMENT, False),
                    ),
                ): bool,
                vol.Required(
                    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
                    default=self._config_entry.options.get(
                        CONF_SYNTHETIC_CAP_ALERTS_CREATE,
                        self._config_entry.data.get(
                            CONF_SYNTHETIC_CAP_ALERTS_CREATE, False
                        ),
                    ),
                ): bool,
            }
        )

        errors = {}
        if user_input is not None:
            try:
                self.data.update(user_input)
                self.data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = (
                    user_input.get(CONF_SYNTHETIC_CAP_ALERTS_CREATE) is True
                )
                self.data[CONF_WARNING_IMAGE_CACHE] = False
                if self.data.get(CONF_WARNING_ENRICHMENT) is True:
                    return await self.async_step_warning_images()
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
