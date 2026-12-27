"""Binary sensor for active warnings returned by the BoM coordinate API."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import BomDataUpdateCoordinator
from .const import (
    ATTRIBUTION,
    COLLECTOR,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
    DOMAIN,
    MODEL_NAME,
    SHORT_ATTRIBUTION,
)
from .entry_settings import entry_setting, warnings_basename
from .PyBoM.warning_cap import representative_alert_attributes


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the active warnings binary sensor when warnings are enabled."""
    if entry_setting(config_entry, CONF_WARNINGS_CREATE) is not True:
        return
    basename = warnings_basename(config_entry)
    if basename is not None:
        async_add_entities(
            [
                ActiveWarningsBinarySensor(
                    hass.data[DOMAIN][config_entry.entry_id], basename
                )
            ]
        )


class ActiveWarningsBinarySensor(
    CoordinatorEntity[BomDataUpdateCoordinator], BinarySensorEntity
):
    """Report whether the latest successful snapshot contains active warnings."""

    _attr_icon = "mdi:alert"
    _attr_attribution = ATTRIBUTION

    def __init__(self, hass_data, basename: str) -> None:
        """Use the same warning device and naming convention as the count sensor."""
        super().__init__(hass_data[COORDINATOR])
        self.collector = hass_data[COLLECTOR]
        self._attr_unique_id = f"{basename}_active_warnings"
        self._attr_name = f"{basename} Active Warnings"
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, basename)},
            manufacturer=SHORT_ATTRIBUTION,
            model=MODEL_NAME,
            name=basename,
        )

    @property
    def available(self) -> bool:
        """Do not present unavailable or invalid warning data as an all-clear."""
        return (
            super().available
            and self.collector.last_update_success
            and self.collector.warnings_update_success
            and self.coordinator.active_warning_snapshot is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Use the same active snapshot as subsequent warning transforms."""
        if not self.available:
            return None
        return bool(self.coordinator.active_warning_snapshot)

    @property
    def extra_state_attributes(self) -> dict | None:
        """Expose one flat alert for cards only when Synthetic-CAP is enabled."""
        if not self.available:
            return None
        snapshot = self.coordinator.synthetic_cap_snapshot
        if snapshot is None:
            return None
        return representative_alert_attributes(snapshot)
