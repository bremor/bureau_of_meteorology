"""The BOM integration."""

import asyncio
import datetime
import inspect
import logging
from collections.abc import Mapping
from time import time
from typing import Any, Protocol, cast

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import debounce
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    COLLECTOR,
    CONF_AUTOMATIC_STATION,
    CONF_FORECAST_LOCATION,
    CONF_FORECASTS_BASENAME,
    CONF_OBSERVATION_STATION,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
    COORDINATOR,
    DOMAIN,
    UPDATE_LISTENER,
)
from .entry_settings import (
    entry_setting,
    expected_entity_keys,
    synthetic_cap_enabled,
    warning_image_cache_enabled,
)
from .PyBoM.api_client import BoMApiError, NewApiClient
from .PyBoM.new_collector import NewApiCollector
from .PyBoM.places import find_unambiguous_nearby_place, search_places
from .PyBoM.warning_activity import active_warnings
from .PyBoM.warning_cap import map_warnings_to_cap
from .user_notices import async_setup_global_notices
from .weather_deprecation import (
    WEATHER_IDENTITY,
    async_clear_hourly_deprecation,
    async_weather_unique_ids,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "weather", "binary_sensor"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

DEFAULT_SCAN_INTERVAL = datetime.timedelta(minutes=5)
DEBOUNCE_TIME = 60  # in seconds


async def async_setup(hass: HomeAssistant, config: dict):
    """Set up the BOM component."""
    hass.data.setdefault(DOMAIN, {})
    async_setup_global_notices(hass)
    return True


class _VersionedEntryUpdater(Protocol):
    """The config entry update interface on newer Home Assistant releases."""

    def __call__(
        self, entry: ConfigEntry, /, *, data: Mapping[str, Any], version: int
    ) -> bool: ...


@callback
def _async_update_entry_version(
    hass: HomeAssistant, config_entry: ConfigEntry, data, version: int
) -> None:
    """Save migrated data and the new entry version.

    Current Home Assistant refuses direct writes to ``ConfigEntry.version`` and
    takes the version through ``async_update_entry``. Older releases (such as
    2023.9) have no ``version`` argument there, so set it directly on those.
    """
    update_entry = hass.config_entries.async_update_entry
    if "version" in inspect.signature(update_entry).parameters:
        # Narrow the API type only after checking the runtime signature.
        cast(_VersionedEntryUpdater, update_entry)(
            config_entry, data=data, version=version
        )
    else:
        config_entry.version = version
        update_entry(config_entry, data=data)


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    """Migrate old entry."""
    _LOGGER.debug("Migrating from version %s", config_entry.version)

    if config_entry.version == 1:
        new = {**config_entry.data}
        if CONF_FORECASTS_BASENAME in new:
            new[CONF_WEATHER_NAME] = config_entry.data[CONF_FORECASTS_BASENAME]

        _async_update_entry_version(hass, config_entry, new, 2)

    if config_entry.version == 2:
        _async_update_entry_version(hass, config_entry, config_entry.data, 3)

    _LOGGER.info("Migration to version %s successful", config_entry.version)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up BOM from a config entry."""
    if entry.options.get(CONF_PLACE_ID):
        place_config = entry.options
    elif entry.data.get(CONF_PLACE_ID):
        place_config = entry.data
    else:
        place_config = {**entry.data, **entry.options}
    place_id = place_config.get(CONF_PLACE_ID)
    latitude = place_config.get(CONF_LATITUDE)
    longitude = place_config.get(CONF_LONGITUDE)

    if not place_id:
        if not isinstance(latitude, (int, float)) or not isinstance(
            longitude, (int, float)
        ):
            raise ConfigEntryNotReady(
                "The saved location has no coordinates; choose a BoM place in Configure"
            )
        client = NewApiClient(async_get_clientsession(hass))
        try:
            candidates = await search_places(
                client,
                entry.data.get(CONF_PLACE_NAME) or entry.title,
            )
        except (BoMApiError, aiohttp.ClientError, TimeoutError) as err:
            raise ConfigEntryNotReady(
                "Unable to resolve the saved location using BoM place search"
            ) from err
        place = find_unambiguous_nearby_place(candidates, latitude, longitude)
        if place is None:
            raise ConfigEntryNotReady(
                "Choose the matching BoM place in Configure before this entry can load"
            )
        coordinate = place["coordinate"]
        place_id = place["id"]
        latitude = coordinate["latitude"]
        longitude = coordinate["longitude"]
        new_data = {
            **entry.data,
            CONF_PLACE_ID: place_id,
            CONF_PLACE_NAME: place["name"],
            CONF_LATITUDE: latitude,
            CONF_LONGITUDE: longitude,
        }
        hass.config_entries.async_update_entry(entry, data=new_data)
        place_config = new_data

    if latitude is None or longitude is None:
        raise ConfigEntryNotReady("The selected BoM place has no coordinates")

    create_warnings = entry_setting(entry, CONF_WARNINGS_CREATE)
    warning_enrichment = entry_setting(entry, CONF_WARNING_ENRICHMENT, False)
    client = NewApiClient(async_get_clientsession(hass))
    image_cache = None
    if warning_image_cache_enabled(entry):
        from .PyBoM.warning_images import WarningImageCache

        media_dirs = getattr(getattr(hass, "config", None), "media_dirs", None)
        if media_dirs:
            media_id, root = next(iter(media_dirs.items()))
            try:
                image_cache = WarningImageCache(
                    root, media_id, entry.entry_id, client.warning_image
                )
            except (OSError, TypeError, ValueError) as error:
                _LOGGER.warning(
                    "Warning image caching unavailable: %s", type(error).__name__
                )
        else:
            _LOGGER.warning("Warning image caching unavailable: no media directory")
    else:
        # Disabling caching also removes files left by earlier enabled runs.
        await _async_remove_warning_image_cache(hass, entry)
    try:
        collector = NewApiCollector(
            client,
            place_id,
            latitude,
            longitude,
            station_id=place_config.get(CONF_OBSERVATION_STATION, "auto"),
            automatic_station_id=place_config.get(CONF_AUTOMATIC_STATION, "auto"),
            forecast_location=place_config.get(CONF_FORECAST_LOCATION),
            warning_image_cache=image_cache,
            warning_enrichment_enabled=(
                create_warnings is True and warning_enrichment is True
            ),
        )
    except ValueError as err:
        raise ConfigEntryNotReady(
            "Invalid saved BoM forecast location; select a location in Configure"
        ) from err
    coordinator = BomDataUpdateCoordinator(
        hass=hass, collector=collector, config_entry=entry
    )
    coordinator.synthetic_cap_enabled = synthetic_cap_enabled(entry)
    if getattr(coordinator, "config_entry", None) is None:
        coordinator.config_entry = entry
    try:
        await coordinator.async_refresh()
    except (BoMApiError, aiohttp.ClientError, TimeoutError) as ex:
        raise ConfigEntryNotReady from ex

    if collector.locations_data is None:
        raise ConfigEntryNotReady("Unable to retrieve place details from BoM")

    hass_data = hass.data.setdefault(DOMAIN, {})
    hass_data[entry.entry_id] = {
        COLLECTOR: collector,
        COORDINATOR: coordinator,
    }

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        hass_data.pop(entry.entry_id, None)
        raise

    if hasattr(coordinator, "async_register_entity_registry_listener"):
        coordinator.async_register_entity_registry_listener()
    update_listener = entry.add_update_listener(async_update_options)
    hass.data[DOMAIN][entry.entry_id][UPDATE_LISTENER] = update_listener

    return True


async def _async_remove_warning_image_cache(hass: HomeAssistant, entry: ConfigEntry):
    """Remove only this config entry's image files, off the event loop."""
    from .PyBoM.warning_images import WarningImageCache

    media_dirs = getattr(getattr(hass, "config", None), "media_dirs", None) or {}
    for root in set(media_dirs.values()):
        try:
            await asyncio.to_thread(
                WarningImageCache.remove_entry_files, root, entry.entry_id
            )
        except (OSError, ValueError) as error:
            _LOGGER.warning(
                "Could not clean up warning images for entry %s: %s",
                entry.entry_id,
                type(error).__name__,
            )


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove entry-owned image files and the migration notice."""
    await _async_remove_warning_image_cache(hass, entry)
    async_clear_hourly_deprecation(hass, entry)


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry):
    """Handle config entry updates."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Remove unconfigured entities and unload the config entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    entities_to_keep = expected_entity_keys(entry)
    entity_registry = er.async_get(hass)
    entry_data = hass.data[DOMAIN][entry.entry_id]
    daily_id, hourly_id = async_weather_unique_ids(
        entity_registry, entry, preferred_name=entry_data.get(WEATHER_IDENTITY)
    )
    entities_to_keep = {key for key in entities_to_keep if key[0] != "weather"}
    entities_to_keep.add(("weather", daily_id))
    if hourly_id is not None:
        entities_to_keep.add(("weather", hourly_id))
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        domain = entity.entity_id.partition(".")[0]
        if (domain, entity.unique_id) not in entities_to_keep:
            if getattr(entity, "disabled_by", None) == er.RegistryEntryDisabler.USER:
                _LOGGER.debug(
                    "Preserving user-disabled %s in entity registry",
                    entity.entity_id,
                )
                continue
            entity_registry.async_remove(entity_id=entity.entity_id)
            _LOGGER.debug("Removing %s from entity registry", entity.entity_id)

    coordinator = entry_data.get(COORDINATOR)
    if coordinator is not None:
        if hasattr(coordinator, "async_unregister_entity_registry_listener"):
            coordinator.async_unregister_entity_registry_listener()
        elif getattr(coordinator, "entity_registry_updated_unsub", None) is not None:
            coordinator.entity_registry_updated_unsub()
            coordinator.entity_registry_updated_unsub = None
    update_listener = entry_data[UPDATE_LISTENER]
    update_listener()
    hass.data[DOMAIN].pop(entry.entry_id)
    if not warning_image_cache_enabled(entry):
        await _async_remove_warning_image_cache(hass, entry)
    return True


class BomDataUpdateCoordinator(DataUpdateCoordinator):
    """Data update coordinator for Bureau of Meteorology."""

    def __init__(
        self,
        hass: HomeAssistant,
        collector: NewApiCollector,
        config_entry: ConfigEntry | None = None,
    ) -> None:
        """Initialise the data update coordinator."""
        self.collector = collector
        self.active_warning_snapshot: list[dict] | None = None
        self.synthetic_cap_enabled = False
        self.synthetic_cap_snapshot: list[dict] | None = None
        coordinator_kwargs = {}
        if (
            "config_entry"
            in inspect.signature(DataUpdateCoordinator.__init__).parameters
        ):
            coordinator_kwargs["config_entry"] = config_entry
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_method=self._async_refresh_data,
            update_interval=DEFAULT_SCAN_INTERVAL,
            request_refresh_debouncer=debounce.Debouncer(
                hass, _LOGGER, cooldown=DEBOUNCE_TIME, immediate=True
            ),
            **coordinator_kwargs,
        )
        if config_entry is not None and getattr(self, "config_entry", None) is None:
            self.config_entry = config_entry
        self.entity_registry_updated_unsub = None

    def async_register_entity_registry_listener(self) -> None:
        """Subscribe to entity-registry updates for this coordinator's entry."""
        if self.entity_registry_updated_unsub is not None:
            return
        self.entity_registry_updated_unsub = self.hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, self.entity_registry_updated
        )

    def async_unregister_entity_registry_listener(self) -> None:
        """Unsubscribe from entity-registry updates if currently subscribed."""
        unsub = self.entity_registry_updated_unsub
        self.entity_registry_updated_unsub = None
        if unsub is not None:
            unsub()

    async def _async_refresh_data(self):
        """Refresh once and share the active warning selection for this update."""
        data = await self.collector.async_update()
        self.active_warning_snapshot = None
        if (
            self.collector.last_update_success
            and self.collector.warnings_update_success
        ):
            envelope = self.collector.warnings_data
            if isinstance(envelope, dict):
                self.active_warning_snapshot = active_warnings(
                    envelope.get("data"), time()
                )
        self.synthetic_cap_snapshot = None
        if self.synthetic_cap_enabled and self.active_warning_snapshot is not None:
            self.synthetic_cap_snapshot = map_warnings_to_cap(
                self.active_warning_snapshot
            )
        return data

    @callback
    def entity_registry_updated(self, event):
        """Handle entity registry update events."""
        if event.data["action"] == "remove":
            self.remove_empty_devices()

    def remove_empty_devices(self):
        """Remove devices with no entities."""
        if self.config_entry is None:
            return
        entity_registry = er.async_get(self.hass)
        device_registry = dr.async_get(self.hass)
        device_list = dr.async_entries_for_config_entry(
            device_registry, self.config_entry.entry_id
        )

        for device_entry in device_list:
            entities = er.async_entries_for_device(
                entity_registry, device_entry.id, include_disabled_entities=True
            )

            if not entities:
                _LOGGER.debug("Removing orphaned device: %s", device_entry.name)
                device_registry.async_remove_device(device_entry.id)
