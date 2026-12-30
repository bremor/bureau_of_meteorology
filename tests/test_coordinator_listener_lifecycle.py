"""Config-entry lifecycle tests for the coordinator's entity-registry listener."""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import EventBus
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology.const import (
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    COORDINATOR,
    DOMAIN,
)
from custom_components.bureau_of_meteorology.PyBoM import (
    new_collector as collector_module,
)
from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError


def _make_entry(entry_id: str = "entry-1"):
    return SimpleNamespace(
        entry_id=entry_id,
        data={
            CONF_LATITUDE: -37.81,
            CONF_LONGITUDE: 144.96,
            CONF_PLACE_ID: "melbourne",
            CONF_PLACE_NAME: "Melbourne",
        },
        options={},
        title="Melbourne",
        add_update_listener=MagicMock(return_value=MagicMock()),
        async_on_unload=MagicMock(),
    )


def _make_hass():
    hass = SimpleNamespace(
        data={},
        loop=asyncio.get_running_loop(),
        loop_thread_id=threading.get_ident(),
        is_stopping=False,
        verify_event_loop_thread=lambda _what: None,
        async_add_hass_job=lambda job, *args: job.target(*args),
        async_run_hass_job=lambda job, *args: job.target(*args),
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
            async_update_entry=MagicMock(),
        ),
    )
    hass.bus = EventBus(hass)
    return hass


def _listener_count(hass) -> int:
    return hass.bus.async_listeners().get(er.EVENT_ENTITY_REGISTRY_UPDATED, 0)


def _stub_registries(monkeypatch, devices_by_entry):
    entity_registry = MagicMock()
    entity_registry.async_entries_for_device.return_value = []
    entity_registry.async_entries_for_config_entry.return_value = []
    device_registry = MagicMock()
    monkeypatch.setattr(integration.er, "async_get", lambda _hass: entity_registry)
    monkeypatch.setattr(integration.dr, "async_get", lambda _hass: device_registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _reg, _entry_id: [],
    )
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_device",
        lambda _reg, _device_id, include_disabled_entities=True: [],
    )
    monkeypatch.setattr(
        integration.dr,
        "async_entries_for_config_entry",
        lambda _reg, entry_id: list(devices_by_entry.get(entry_id, [])),
    )
    return device_registry


@pytest.fixture
def lifecycle_env(monkeypatch):
    monkeypatch.setattr(integration, "async_get_clientsession", lambda _hass: object())
    monkeypatch.setattr(integration.debounce.Debouncer, "async_call", AsyncMock())
    monkeypatch.setattr(
        integration.debounce.Debouncer, "async_cancel", lambda _self: None
    )

    async def ok_update(self):
        self.locations_data = {"data": {"name": "Melbourne"}}
        self.observations_data = {"data": {}}
        self.daily_forecasts_data = {"data": []}
        self.hourly_forecasts_data = {"data": []}
        self.warnings_data = {"data": []}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", ok_update)
    created: list[integration.BomDataUpdateCoordinator] = []
    orig_cls = integration.BomDataUpdateCoordinator

    def tracking_cls(*args, **kwargs):
        coord = orig_cls(*args, **kwargs)
        created.append(coord)
        return coord

    monkeypatch.setattr(integration, "BomDataUpdateCoordinator", tracking_cls)
    return _make_hass, created


@pytest.mark.asyncio
async def test_failed_setup_and_retry_do_not_leak_listener(lifecycle_env, monkeypatch):
    make_hass, created = lifecycle_env
    hass = make_hass()
    entry = _make_entry()

    async def boom_api(self):
        raise BoMApiError(503, "https://api.bom.gov.au")

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", boom_api)
    with pytest.raises(ConfigEntryNotReady):
        await integration.async_setup_entry(hass, entry)
    assert _listener_count(hass) == 0
    assert entry.entry_id not in hass.data.get(DOMAIN, {})

    async def missing_location(self):
        self.locations_data = None

    monkeypatch.setattr(
        collector_module.NewApiCollector, "async_update", missing_location
    )
    with pytest.raises(ConfigEntryNotReady, match="place details"):
        await integration.async_setup_entry(hass, entry)
    assert _listener_count(hass) == 0
    assert entry.entry_id not in hass.data.get(DOMAIN, {})

    async def ok_update(self):
        self.locations_data = {"data": {"name": "Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", ok_update)
    hass.config_entries.async_forward_entry_setups = AsyncMock(
        side_effect=RuntimeError("platform boom")
    )
    with pytest.raises(RuntimeError, match="platform boom"):
        await integration.async_setup_entry(hass, entry)
    assert _listener_count(hass) == 0
    assert entry.entry_id not in hass.data.get(DOMAIN, {})

    # Retry succeeds and subscribes exactly one listener.
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    assert await integration.async_setup_entry(hass, entry) is True
    assert _listener_count(hass) == 1
    assert len(created) == 4
    assert created[-1].entity_registry_updated_unsub is not None


@pytest.mark.asyncio
async def test_failed_platform_unload_keeps_listener_active(lifecycle_env, monkeypatch):
    make_hass, _created = lifecycle_env
    hass = make_hass()
    entry = _make_entry()
    orphan = SimpleNamespace(id="dev-1", name="Orphan")
    device_registry = _stub_registries(monkeypatch, {entry.entry_id: [orphan]})

    assert await integration.async_setup_entry(hass, entry) is True
    assert _listener_count(hass) == 1

    hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
    assert await integration.async_unload_entry(hass, entry) is False
    assert _listener_count(hass) == 1

    hass.bus.async_fire(er.EVENT_ENTITY_REGISTRY_UPDATED, {"action": "remove"})
    await asyncio.sleep(0)
    device_registry.async_remove_device.assert_called_once_with("dev-1")


@pytest.mark.asyncio
async def test_unload_and_repeated_reloads_keep_only_latest_listener(
    lifecycle_env, monkeypatch
):
    make_hass, created = lifecycle_env
    hass = make_hass()
    entry = _make_entry()
    _stub_registries(monkeypatch, {entry.entry_id: []})

    assert await integration.async_setup_entry(hass, entry) is True
    assert _listener_count(hass) == 1
    assert await integration.async_unload_entry(hass, entry) is True
    assert _listener_count(hass) == 0

    for _ in range(2):
        assert await integration.async_setup_entry(hass, entry) is True
        assert _listener_count(hass) == 1
        assert await integration.async_unload_entry(hass, entry) is True
        assert _listener_count(hass) == 0

    assert await integration.async_setup_entry(hass, entry) is True
    assert _listener_count(hass) == 1

    spies = []
    for coord in created:
        spy = MagicMock()
        monkeypatch.setattr(coord, "remove_empty_devices", spy)
        spies.append(spy)

    hass.bus.async_fire(er.EVENT_ENTITY_REGISTRY_UPDATED, {"action": "remove"})
    await asyncio.sleep(0)
    for old_spy in spies[:-1]:
        old_spy.assert_not_called()
    spies[-1].assert_called_once()


@pytest.mark.asyncio
async def test_unloading_one_entry_does_not_affect_other_entry(
    lifecycle_env, monkeypatch
):
    make_hass, _created = lifecycle_env
    hass = make_hass()
    entry_a = _make_entry("entry-a")
    entry_b = _make_entry("entry-b")
    orphan_a = SimpleNamespace(id="dev-a", name="Orphan A")
    orphan_b = SimpleNamespace(id="dev-b", name="Orphan B")
    device_registry = _stub_registries(
        monkeypatch, {"entry-a": [orphan_a], "entry-b": [orphan_b]}
    )

    assert await integration.async_setup_entry(hass, entry_a) is True
    assert await integration.async_setup_entry(hass, entry_b) is True
    assert _listener_count(hass) == 2

    coord_a = hass.data[DOMAIN]["entry-a"][COORDINATOR]
    spy_a = MagicMock()
    monkeypatch.setattr(coord_a, "remove_empty_devices", spy_a)

    assert await integration.async_unload_entry(hass, entry_a) is True
    assert _listener_count(hass) == 1

    hass.bus.async_fire(er.EVENT_ENTITY_REGISTRY_UPDATED, {"action": "remove"})
    await asyncio.sleep(0)
    spy_a.assert_not_called()
    device_registry.async_remove_device.assert_called_once_with("dev-b")


@pytest.mark.asyncio
async def test_coordinator_forwards_config_entry_only_when_supported(monkeypatch):
    seen: list[dict] = []
    entry = _make_entry("entry-cfg")
    hass = _make_hass()
    collector = SimpleNamespace(async_update=AsyncMock())

    def modern_init(
        self,
        hass,
        logger,
        *,
        name,
        config_entry=None,
        update_interval=None,
        update_method=None,
        request_refresh_debouncer=None,
    ):
        seen.append({"config_entry": config_entry, "name": name})
        self.hass = hass
        self.config_entry = config_entry

    def legacy_init(
        self,
        hass,
        logger,
        *,
        name,
        update_interval=None,
        update_method=None,
        request_refresh_debouncer=None,
    ):
        seen.append({"name": name})
        self.hass = hass

    monkeypatch.setattr(integration.DataUpdateCoordinator, "__init__", modern_init)
    modern_coord = integration.BomDataUpdateCoordinator(
        hass=hass, collector=collector, config_entry=entry
    )
    assert seen[-1] == {"config_entry": entry, "name": DOMAIN}
    assert modern_coord.config_entry is entry

    monkeypatch.setattr(integration.DataUpdateCoordinator, "__init__", legacy_init)
    legacy_coord = integration.BomDataUpdateCoordinator(
        hass=hass, collector=collector, config_entry=entry
    )
    assert seen[-1] == {"name": DOMAIN}
    assert legacy_coord.config_entry is entry
