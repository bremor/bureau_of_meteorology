"""Tests for shared entity setup and registry cleanup settings (#521)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology import binary_sensor as binary_platform
from custom_components.bureau_of_meteorology import sensor as sensor_platform
from custom_components.bureau_of_meteorology import weather as weather_platform
from custom_components.bureau_of_meteorology.const import (
    ATTR_API_NOW_LATER_LABEL,
    ATTR_API_TEMP,
    ATTR_API_TEMP_MAX,
    COLLECTOR,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_OBSERVATIONS_MONITORED,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
    COORDINATOR,
    DOMAIN,
    UPDATE_LISTENER,
)
from custom_components.bureau_of_meteorology.entry_settings import expected_entity_keys


def _fake_hass_data():
    collector = SimpleNamespace(
        observations_data={"data": {}},
        daily_forecasts_data={"data": []},
        hourly_forecasts_data={"data": []},
        warnings_data={"data": []},
        last_update_success=True,
    )
    coordinator = SimpleNamespace(
        async_add_listener=lambda _cb: lambda: None,
        last_update_success=True,
    )
    return {COLLECTOR: collector, COORDINATOR: coordinator}


def _registry_entry(entity_id: str, unique_id: str, disabled_by=None):
    return SimpleNamespace(
        entity_id=entity_id,
        unique_id=unique_id,
        platform=DOMAIN,
        disabled_by=disabled_by,
    )


@pytest.mark.asyncio
async def test_sensor_setup_skips_obsolete_keys_and_logs_warning(caplog):
    hass = SimpleNamespace(data={DOMAIN: {"entry-1": _fake_hass_data()}})
    entry = SimpleNamespace(
        entry_id="entry-1",
        data={
            CONF_OBSERVATIONS_CREATE: True,
            CONF_OBSERVATIONS_BASENAME: "Station",
            CONF_OBSERVATIONS_MONITORED: ["obsolete_obs", ATTR_API_TEMP],
            CONF_FORECASTS_CREATE: True,
            CONF_FORECASTS_BASENAME: "Home",
            CONF_FORECASTS_DAYS: 1,
            CONF_FORECASTS_MONITORED: [
                "obsolete_fc",
                ATTR_API_NOW_LATER_LABEL,
                ATTR_API_TEMP_MAX,
            ],
            CONF_WARNINGS_CREATE: True,
        },
        options={},
    )
    added = []

    with caplog.at_level("WARNING"):
        await sensor_platform.async_setup_entry(
            hass, entry, lambda entities, **_kw: added.extend(entities)
        )

    ids = {entity.unique_id for entity in added}
    assert ids == {
        f"Station_{ATTR_API_TEMP}",
        f"Home_{ATTR_API_NOW_LATER_LABEL}",
        f"Home_0_{ATTR_API_TEMP_MAX}",
        f"Home_1_{ATTR_API_TEMP_MAX}",
        "Home_warnings",
    }
    assert "obsolete_obs" in caplog.text
    assert "obsolete_fc" in caplog.text
    assert ("sensor", "Home_warnings") in expected_entity_keys(entry)


@pytest.mark.asyncio
async def test_unload_syncs_registry_preserves_disabled_and_other_entry(monkeypatch):
    entry = SimpleNamespace(
        entry_id="entry-1",
        data={
            CONF_OBSERVATIONS_CREATE: True,
            CONF_OBSERVATIONS_BASENAME: "OldStation",
            CONF_OBSERVATIONS_MONITORED: [ATTR_API_TEMP],
            CONF_FORECASTS_CREATE: True,
            CONF_FORECASTS_BASENAME: "OldHome",
            CONF_FORECASTS_DAYS: 2,
            CONF_FORECASTS_MONITORED: [ATTR_API_NOW_LATER_LABEL, ATTR_API_TEMP_MAX],
            CONF_WARNINGS_CREATE: True,
            CONF_WARNING_ENRICHMENT: True,
            CONF_WARNING_IMAGE_CACHE: True,
            CONF_WEATHER_NAME: "OldWeather",
        },
        options={
            CONF_OBSERVATIONS_BASENAME: "NewStation",
            CONF_FORECASTS_BASENAME: "NewHome",
            CONF_FORECASTS_DAYS: 0,
            CONF_WARNINGS_BASENAME: "Alerts",
            CONF_WARNING_IMAGE_CACHE: False,
            CONF_WEATHER_NAME: "NewWeather",
        },
    )
    entry_entities = [
        _registry_entry("sensor.new_temp", f"NewStation_{ATTR_API_TEMP}"),
        _registry_entry("sensor.old_temp", f"OldStation_{ATTR_API_TEMP}"),
        _registry_entry("sensor.now_later", f"NewHome_{ATTR_API_NOW_LATER_LABEL}"),
        _registry_entry("sensor.day0", f"NewHome_0_{ATTR_API_TEMP_MAX}"),
        _registry_entry("sensor.day1", f"NewHome_1_{ATTR_API_TEMP_MAX}"),
        _registry_entry("sensor.alerts", "Alerts_warnings"),
        _registry_entry("sensor.old_warn", "OldHome_warnings"),
        _registry_entry("binary_sensor.active", "Alerts_active_warnings"),
        _registry_entry("binary_sensor.old_active", "OldHome_active_warnings"),
        _registry_entry(
            "binary_sensor.disabled_active",
            "Disabled_active_warnings",
            disabled_by=er.RegistryEntryDisabler.USER,
        ),
        _registry_entry("weather.new", "NewWeather"),
        _registry_entry("weather.new_h", "NewWeather_hourly"),
        _registry_entry("weather.old", "OldWeather"),
        _registry_entry(
            "sensor.user_disabled",
            "Legacy_temp",
            disabled_by=er.RegistryEntryDisabler.USER,
        ),
    ]
    other_entities = [_registry_entry("sensor.other", "Other_temp")]
    removed = []

    registry = MagicMock()
    registry.async_remove.side_effect = lambda entity_id: removed.append(entity_id)

    monkeypatch.setattr(integration.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _reg, eid: entry_entities if eid == "entry-1" else other_entities,
    )
    remove_cache = AsyncMock()
    monkeypatch.setattr(integration, "_async_remove_warning_image_cache", remove_cache)

    unsub = MagicMock()
    hass = SimpleNamespace(
        data={DOMAIN: {"entry-1": {UPDATE_LISTENER: unsub}, "entry-2": {}}},
        config_entries=SimpleNamespace(
            async_unload_platforms=AsyncMock(return_value=True)
        ),
    )

    assert await integration.async_unload_entry(hass, entry) is True
    assert set(removed) == {
        "sensor.old_temp",
        "sensor.day1",
        "sensor.old_warn",
        "binary_sensor.old_active",
        "weather.old",
    }
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(
        entry, ["sensor", "weather", "binary_sensor"]
    )
    assert "sensor.user_disabled" not in removed
    assert "sensor.other" not in removed
    assert "entry-2" in hass.data[DOMAIN]
    remove_cache.assert_awaited_once_with(hass, entry)
    unsub.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_hourly", [False, True])
async def test_setup_and_cleanup_agree_for_weather_and_warnings_fallback(
    monkeypatch, legacy_hourly
):
    entry = SimpleNamespace(
        entry_id="entry-migrated",
        data={
            CONF_FORECASTS_CREATE: True,
            CONF_FORECASTS_BASENAME: "Migrated",
            CONF_FORECASTS_DAYS: 0,
            CONF_FORECASTS_MONITORED: [ATTR_API_TEMP_MAX],
            CONF_WARNINGS_CREATE: True,
            CONF_WEATHER_NAME: "MigratedWeather",
        },
        options={},
        async_on_unload=MagicMock(),
    )
    hourly_key = ("weather", "MigratedWeather_hourly")
    registry = MagicMock()
    registered = []
    if legacy_hourly:
        registered = [
            SimpleNamespace(
                entity_id="weather.migrated_custom",
                unique_id="MigratedWeather",
                platform=DOMAIN,
            ),
            SimpleNamespace(
                entity_id="weather.migrated_hourly_custom",
                unique_id=hourly_key[1],
                platform=DOMAIN,
            ),
        ]
    monkeypatch.setattr(er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        er, "async_entries_for_config_entry", lambda _reg, _eid: registered
    )
    monkeypatch.setattr(ir, "async_create_issue", MagicMock())
    monkeypatch.setattr(ir, "async_delete_issue", MagicMock())
    hass = SimpleNamespace(
        data={DOMAIN: {"entry-migrated": _fake_hass_data()}},
        bus=SimpleNamespace(async_listen=MagicMock()),
    )
    sensors = []
    weathers = []
    binaries = []

    await sensor_platform.async_setup_entry(
        hass, entry, lambda entities, **_kw: sensors.extend(entities)
    )
    await weather_platform.async_setup_entry(
        hass, entry, lambda entities, **_kw: weathers.extend(entities)
    )

    await binary_platform.async_setup_entry(
        hass, entry, lambda entities, **_kw: binaries.extend(entities)
    )

    created = (
        {("sensor", s.unique_id) for s in sensors}
        | {("weather", w.unique_id) for w in weathers}
        | {("binary_sensor", b.unique_id) for b in binaries}
    )
    # Cleanup may retain a legacy hourly entity but setup must not create
    # one for an entry without a matching registry record.
    retained = expected_entity_keys(entry)
    assert hourly_key in retained
    assert created == (retained if legacy_hourly else retained - {hourly_key})


@pytest.mark.asyncio
async def test_setup_entry_does_not_merge_partial_location_records(monkeypatch):
    seen = {}

    class FakeCollector:
        def __init__(self, _client, place_id, latitude, longitude, **_kw):
            seen["args"] = (place_id, latitude, longitude)

        async def async_update(self):
            return None

    class FakeCoord:
        def __init__(self, _hass, collector, config_entry=None):
            self.collector = collector
            self.config_entry = config_entry

        async def async_refresh(self):
            await self.collector.async_update()

    monkeypatch.setattr(integration, "async_get_clientsession", lambda _hass: object())
    monkeypatch.setattr(integration, "NewApiCollector", FakeCollector)
    monkeypatch.setattr(integration, "BomDataUpdateCoordinator", FakeCoord)

    entry = SimpleNamespace(
        entry_id="entry-partial",
        data={
            CONF_PLACE_ID: "data-place",
            CONF_PLACE_NAME: "Data Place",
            CONF_LATITUDE: -37.81,
            CONF_LONGITUDE: 144.96,
        },
        options={CONF_PLACE_ID: "options-place"},
        title="Partial",
        add_update_listener=MagicMock(),
    )
    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_update_entry=MagicMock(),
        ),
    )

    with pytest.raises(integration.ConfigEntryNotReady):
        await integration.async_setup_entry(hass, entry)
    assert "args" not in seen
