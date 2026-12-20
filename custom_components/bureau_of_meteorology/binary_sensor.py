"""Optional CAP-compatible warning binary sensor for a BoM forecast location."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .cap_warnings import active_warnings, cap_attributes
from .const import (
    ATTRIBUTION,
    COLLECTOR,
    CONF_FORECASTS_BASENAME,
    CONF_WARNINGS_BASENAME,
    COORDINATOR,
    DOMAIN,
    MODEL_NAME,
    SHORT_ATTRIBUTION,
)

# Kept separate from the existing warnings sensor option.
CONF_CAP_WARNINGS_CREATE = "cap_warnings_create"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Create the optional binary sensor once, not once per forecast day."""
    enabled = entry.options.get(
        CONF_CAP_WARNINGS_CREATE, entry.data.get(CONF_CAP_WARNINGS_CREATE, False)
    )
    if not enabled:
        return
    name = entry.options.get(
        CONF_FORECASTS_BASENAME,
        entry.data.get(CONF_FORECASTS_BASENAME),
    ) or entry.options.get(
        CONF_WARNINGS_BASENAME, entry.data.get(CONF_WARNINGS_BASENAME)
    )
    if name:
        async_add_entities(
            [CapWarningsBinarySensor(hass.data[DOMAIN][entry.entry_id], name)]
        )


class CapWarningsBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """CAP card attributes derived from the existing warning collector payload."""

    _attr_device_class = BinarySensorDeviceClass.SAFETY
    _attr_should_poll = False

    def __init__(self, hass_data: dict, location_name: str) -> None:
        super().__init__(hass_data[COORDINATOR])
        self.collector = hass_data[COLLECTOR]
        self._attr_name = f"{location_name} CAP Warnings"
        self._attr_unique_id = f"{location_name}_cap_warnings"
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, location_name)},
            manufacturer=SHORT_ATTRIBUTION,
            model=MODEL_NAME,
            name=location_name,
        )

    @property
    def available(self) -> bool:
        return (
            self.coordinator.last_update_success
            and self.collector.last_update_success
            and self.collector.warnings_update_success
        )

    @property
    def is_on(self) -> bool:
        return bool(active_warnings(self.collector.warnings_data.get("data")))

    @property
    def extra_state_attributes(self) -> dict:
        warnings = active_warnings(self.collector.warnings_data.get("data"))
        return {"attribution": ATTRIBUTION, **cap_attributes(warnings)}
