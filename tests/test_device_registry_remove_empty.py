"""Empty devices must be removed with the current device registry API."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components import bureau_of_meteorology as integration


def _make_coordinator(monkeypatch, entities):
    coord = object.__new__(integration.BomDataUpdateCoordinator)
    coord.hass = SimpleNamespace()
    coord.config_entry = SimpleNamespace(entry_id="entry")

    device_entry = SimpleNamespace(id="device-1", name="Test device")
    entity_registry = MagicMock()
    entity_registry.async_entries_for_device.return_value = entities
    device_registry = MagicMock()
    device_registry.async_entries_for_config_entry.return_value = [device_entry]

    monkeypatch.setattr(integration.er, "async_get", lambda _hass: entity_registry)
    monkeypatch.setattr(integration.dr, "async_get", lambda _hass: device_registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_device",
        lambda registry, device_id, **_kwargs: registry.async_entries_for_device(
            device_id
        ),
    )
    monkeypatch.setattr(
        integration.dr,
        "async_entries_for_config_entry",
        lambda registry, entry_id: registry.async_entries_for_config_entry(entry_id),
    )

    return coord, device_registry


def test_device_with_no_entities_is_removed_from_registry(monkeypatch):
    coord, device_registry = _make_coordinator(monkeypatch, entities=[])

    coord.remove_empty_devices()

    device_registry.async_remove_device.assert_called_once_with("device-1")
    device_registry.async_update_device.assert_not_called()


def test_device_that_still_has_entities_is_left_alone(monkeypatch):
    coord, device_registry = _make_coordinator(
        monkeypatch, entities=[SimpleNamespace(entity_id="sensor.test")]
    )

    coord.remove_empty_devices()

    device_registry.async_remove_device.assert_not_called()
    device_registry.async_update_device.assert_not_called()
