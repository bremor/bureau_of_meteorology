"""Manage the legacy hourly weather entity migration notice."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .user_notices import async_clear_notice, async_publish_notice

HOURLY_DEPRECATION_NOTICE = "hourly_weather_deprecated"


@callback
def async_clear_hourly_deprecation(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the notice for this config entry only."""
    async_clear_notice(hass, HOURLY_DEPRECATION_NOTICE, entry_id=entry.entry_id)


@callback
def async_setup_hourly_deprecation(
    hass: HomeAssistant, entry: ConfigEntry, location_name: str
) -> bool:
    """Retain a registered hourly entity and track its migration notice.

    Registry unique IDs, not suggested object IDs, identify the old entities.
    Disabled entries count as existing entities too.
    """
    registry = er.async_get(hass)
    hourly_unique_id = f"{location_name}_hourly"

    def registered_ids() -> tuple[str | None, str | None]:
        entities = {
            entity.unique_id: entity.entity_id
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
            if entity.platform == DOMAIN and entity.entity_id.startswith("weather.")
        }
        return entities.get(hourly_unique_id), entities.get(location_name)

    last_ids = registered_ids()
    if last_ids[0] is None:
        async_clear_hourly_deprecation(hass, entry)
        return False

    def update_notice(ids: tuple[str | None, str | None]) -> None:
        hourly_id, replacement_id = ids
        if hourly_id is None or replacement_id is None:
            async_clear_hourly_deprecation(hass, entry)
            return
        async_publish_notice(
            hass,
            HOURLY_DEPRECATION_NOTICE,
            entry_id=entry.entry_id,
            placeholders={
                "hourly_entity_id": hourly_id,
                "replacement_entity_id": replacement_id,
            },
        )

    @callback
    def registry_updated(event: Event) -> None:
        """Refresh actual IDs after registration, rename or removal."""
        nonlocal last_ids
        if not event.data.get("entity_id", "").startswith("weather."):
            return
        ids = registered_ids()
        if ids != last_ids:
            last_ids = ids
            update_notice(ids)

    # Subscribe before adding entities: a missing replacement may only be
    # registered by the weather platform after this function returns.
    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, registry_updated)
    )
    update_notice(last_ids)
    return True
