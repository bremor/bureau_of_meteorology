"""Manage the legacy hourly weather entity migration notice."""

from homeassistant.components.weather import WeatherEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import CONF_WEATHER_NAME, DOMAIN
from .entry_settings import weather_name
from .user_notices import async_clear_notice, async_publish_notice

HOURLY_DEPRECATION_NOTICE = "hourly_weather_deprecated"
WEATHER_IDENTITY = "weather_identity"


@callback
def async_clear_hourly_deprecation(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the notice for this config entry only."""
    async_clear_notice(hass, HOURLY_DEPRECATION_NOTICE, entry_id=entry.entry_id)


@callback
def async_weather_unique_ids(
    registry: er.EntityRegistry,
    entry: ConfigEntry,
    *,
    preferred_name: str | None = None,
) -> tuple[str, str | None]:
    """Resolve existing weather identities without relying on entity object IDs.

    Prefer the loaded identity during unload, otherwise the configured pair.
    After a configured-name change, retain an
    unambiguous registered pair (including disabled entries) rather than
    creating new registry records or deleting the compatibility entity.
    """
    name = weather_name(entry) if preferred_name is None else preferred_name
    registered = {
        entity.unique_id: entity
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.entity_id.startswith("weather.") and entity.platform == DOMAIN
    }
    hourly_id = f"{name}_hourly"

    def supports_daily(unique_id: str) -> bool:
        features = getattr(registered[unique_id], "supported_features", 0)
        return bool(features & WeatherEntityFeature.FORECAST_DAILY)

    def hourly_only(unique_id: str) -> bool:
        features = getattr(registered[unique_id], "supported_features", 0)
        return bool(features & WeatherEntityFeature.FORECAST_HOURLY) and not (
            supports_daily(unique_id)
        )

    pairs = [
        (unique_id, f"{unique_id}_hourly")
        for unique_id in registered
        if f"{unique_id}_hourly" in registered
        and not hourly_only(unique_id)
        and not supports_daily(f"{unique_id}_hourly")
    ]
    if (name, hourly_id) in pairs:
        return name, hourly_id
    if len(pairs) == 1 and (name not in registered or name == pairs[0][1]):
        return pairs[0]

    if len(registered) == 1:
        # Keep the remaining combined entity after its hourly partner is removed.
        # Feature flags distinguish a daily name ending in "_hourly" from an
        # actual hourly-only record; older disabled records may have no flags.
        unique_id, entity = next(iter(registered.items()))
        if supports_daily(unique_id):
            return unique_id, None
        if unique_id.endswith("_hourly"):
            base = unique_id.removesuffix("_hourly")
            original_name = entry.data.get(CONF_WEATHER_NAME, "Home")
            if hourly_only(unique_id) or (
                getattr(entity, "original_name", None) != unique_id
                and (
                    base in (name, original_name)
                    or getattr(entity, "original_name", None) == f"{base} Hourly"
                )
            ):
                return base, unique_id
        return unique_id, None

    if hourly_id in registered and not supports_daily(hourly_id):
        return name, hourly_id
    return name, None


@callback
def async_setup_hourly_deprecation(
    hass: HomeAssistant,
    entry: ConfigEntry,
    daily_unique_id: str,
    hourly_unique_id: str | None,
) -> None:
    """Track migration notices using the same identities as entity setup."""
    if hourly_unique_id is None:
        async_clear_hourly_deprecation(hass, entry)
        return

    registry = er.async_get(hass)

    def registered_ids() -> tuple[str | None, str | None]:
        entities = {
            entity.unique_id: entity.entity_id
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
            if entity.entity_id.startswith("weather.") and entity.platform == DOMAIN
        }
        return entities.get(hourly_unique_id), entities.get(daily_unique_id)

    last_ids = registered_ids()
    if last_ids[0] is None:
        async_clear_hourly_deprecation(hass, entry)
        return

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
