"""Synthetic-CAP entity configuration, shared refresh and registry lifecycle."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology import binary_sensor, sensor
from custom_components.bureau_of_meteorology.const import (
    COLLECTOR,
    CONF_FORECASTS_BASENAME,
    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
    DOMAIN,
    UPDATE_LISTENER,
)
from custom_components.bureau_of_meteorology.entry_settings import (
    expected_entity_keys,
    synthetic_cap_enabled,
)


def _hass_data(enabled=True):
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={"metadata": {}, "data": []},
        async_update=AsyncMock(return_value={"warnings": 0}),
    )
    coordinator = SimpleNamespace(
        collector=collector,
        last_update_success=True,
        active_warning_snapshot=None,
        synthetic_cap_enabled=enabled,
        synthetic_cap_snapshot=None,
        async_request_refresh=AsyncMock(),
    )
    return {COLLECTOR: collector, COORDINATOR: coordinator}


@pytest.mark.parametrize(
    ("warnings", "saved", "override", "enrichment", "expected"),
    [
        (True, None, None, False, False),
        (True, True, None, False, True),
        (True, True, None, True, True),
        (True, False, True, False, True),
        (True, True, False, True, False),
        (False, True, True, True, False),
    ],
)
@pytest.mark.asyncio
async def test_setup_and_registry_agree(
    warnings, saved, override, enrichment, expected
):
    data = {
        CONF_WARNINGS_CREATE: warnings,
        CONF_FORECASTS_BASENAME: "Legacy",
        CONF_WARNING_ENRICHMENT: enrichment,
        CONF_WARNING_IMAGE_CACHE: False,
    }
    if saved is not None:
        data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = saved
    options = {} if override is None else {CONF_SYNTHETIC_CAP_ALERTS_CREATE: override}
    entry = SimpleNamespace(entry_id="entry", data=data, options=options)
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: _hass_data(expected)}})
    assert synthetic_cap_enabled(entry) is expected
    sensors, binaries = [], []
    await sensor.async_setup_entry(
        hass, entry, lambda entities, **_: sensors.extend(entities)
    )
    await binary_sensor.async_setup_entry(
        hass, entry, lambda entities: binaries.extend(entities)
    )
    keys = {("sensor", entity.unique_id) for entity in sensors} | {
        ("binary_sensor", entity.unique_id) for entity in binaries
    }
    assert keys == {key for key in expected_entity_keys(entry) if key[0] != "weather"}
    assert (("sensor", "Legacy_synthetic_cap_alerts") in keys) is expected
    if expected:
        cap = next(
            entity
            for entity in sensors
            if isinstance(entity, sensor.SyntheticCapAlertsSensor)
        )
        assert cap.name == "Legacy Synthetic-CAP Alerts"
        assert cap.device_info["identifiers"] == {(DOMAIN, "Legacy")}
        assert not cap.should_poll


@pytest.mark.asyncio
async def test_shared_snapshot_count_failure_recovery_and_copy(monkeypatch):
    hass_data = _hass_data()
    collector = hass_data[COLLECTOR]
    coordinator = hass_data[COORDINATOR]
    cap = sensor.SyntheticCapAlertsSensor(hass_data, "Home")
    active = binary_sensor.ActiveWarningsBinarySensor(hass_data, "Home")
    collector.warnings_data["data"] = [
        {
            "id": "one",
            "type_code": "WST",
            "title": "Storm",
            "severity_code": "STD",
            "weather_situation": "Other warning text",
        },
        {
            "id": "two",
            "type_code": "WFL",
            "title": "Flood",
            "severity_code": "MAJ",
            "summary": "Flood summary",
            "weather_situation": "Flood situation",
            "details": "Flood details",
        },
        {"id": "cancelled", "severity_code": "CAN"},
    ]
    mapper = Mock(wraps=integration.map_warnings_to_cap)
    monkeypatch.setattr(integration, "map_warnings_to_cap", mapper)

    async def refresh():
        await integration.BomDataUpdateCoordinator._async_refresh_data(coordinator)

    await refresh()
    assert collector.async_update.await_count == 1
    assert mapper.call_count == 1
    assert cap.available and cap.native_value == 2 and active.is_on
    assert cap.extra_state_attributes["synthetic"] is True
    assert cap.extra_state_attributes["source_format"] == "bom_api"
    assert [alert["event"] for alert in cap.extra_state_attributes["alerts"]] == [
        "Storm",
        "Flood",
    ]
    assert active.extra_state_attributes["event"] == "Flood"
    assert active.extra_state_attributes["awareness_level"] == "3; orange; Severe"
    assert "awareness_type" not in active.extra_state_attributes
    assert "alerts" not in active.extra_state_attributes
    assert active.extra_state_attributes["description"] == (
        "Flood summary\n\nFlood situation\n\nFlood details"
    )
    assert (
        active.extra_state_attributes["description"]
        == cap.extra_state_attributes["alerts"][1]["description"]
    )
    copied = cap.extra_state_attributes["alerts"]
    copied[0]["parameter"][0]["value"] = "changed"
    assert cap.extra_state_attributes["alerts"][0]["parameter"][0]["value"] == "one"
    assert mapper.call_count == 1
    assert collector.warnings_data["data"][0]["title"] == "Storm"

    # Stale cached warnings and invalid responses are not a clear state.
    collector.warnings_update_success = False
    await refresh()
    assert not cap.available and cap.native_value is None
    assert "alerts" not in cap.extra_state_attributes
    assert not active.available and active.is_on is None
    assert active.extra_state_attributes is None
    collector.warnings_update_success = True
    # A successful base-only refresh must not retain a previous description.
    collector.warnings_data["data"] = [
        {"id": "two", "type_code": "WFL", "title": "Flood", "severity_code": "MAJ"}
    ]
    await refresh()
    assert active.is_on is True
    assert "description" not in active.extra_state_attributes
    assert "description" not in cap.extra_state_attributes["alerts"][0]
    collector.warnings_data["data"] = [{}]
    await refresh()
    assert not cap.available and cap.native_value is None
    collector.warnings_data["data"] = []
    await refresh()
    assert cap.available and cap.native_value == 0
    assert cap.extra_state_attributes["alerts"] == []
    assert active.is_on is False
    assert active.extra_state_attributes == {"synthetic": True, "warning_count": 0}
    coordinator.last_update_success = False
    assert cap.native_value is None and active.extra_state_attributes is None
    coordinator.last_update_success = True
    await cap.async_update()
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_disabled_cap_never_maps_even_when_warnings_are_active(monkeypatch):
    hass_data = _hass_data(False)
    coordinator = hass_data[COORDINATOR]
    coordinator.collector.warnings_data["data"] = [
        {"id": "one", "weather_situation": "Enriched warning text"}
    ]
    mapper = Mock()
    monkeypatch.setattr(integration, "map_warnings_to_cap", mapper)
    await integration.BomDataUpdateCoordinator._async_refresh_data(coordinator)
    active = binary_sensor.ActiveWarningsBinarySensor(hass_data, "Home")
    mapper.assert_not_called()
    assert active.is_on is True
    assert active.extra_state_attributes is None
    assert coordinator.synthetic_cap_snapshot is None


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_registry_removes_only_unconfigured_cap_entities(monkeypatch, enabled):
    entry = SimpleNamespace(
        entry_id="entry",
        data={CONF_WARNINGS_CREATE: True, CONF_WARNINGS_BASENAME: "Home"},
        options={CONF_SYNTHETIC_CAP_ALERTS_CREATE: enabled},
    )
    records = [
        SimpleNamespace(entity_id=f"sensor.{name}", unique_id=uid, disabled_by=disabled)
        for name, uid, disabled in (
            ("home_warnings", "Home_warnings", None),
            ("home_synthetic_cap_alerts", "Home_synthetic_cap_alerts", None),
            ("old_synthetic_cap_alerts", "Old_synthetic_cap_alerts", None),
            (
                "disabled_synthetic_cap_alerts",
                "Disabled_synthetic_cap_alerts",
                er.RegistryEntryDisabler.USER,
            ),
        )
    ]
    records.append(
        SimpleNamespace(
            entity_id="binary_sensor.home_active_warnings",
            unique_id="Home_active_warnings",
            disabled_by=None,
        )
    )
    registry = Mock()
    monkeypatch.setattr(integration.er, "async_get", lambda _: registry)
    monkeypatch.setattr(
        integration.er, "async_entries_for_config_entry", lambda *_: records
    )
    monkeypatch.setattr(integration, "_async_remove_warning_image_cache", AsyncMock())
    hass = SimpleNamespace(
        data={DOMAIN: {entry.entry_id: {UPDATE_LISTENER: Mock()}, "other": {}}},
        config_entries=SimpleNamespace(
            async_unload_platforms=AsyncMock(return_value=True)
        ),
    )
    assert await integration.async_unload_entry(hass, entry)
    removed = {
        call.kwargs["entity_id"] for call in registry.async_remove.call_args_list
    }
    expected = {"sensor.old_synthetic_cap_alerts"}
    if not enabled:
        expected.add("sensor.home_synthetic_cap_alerts")
    assert removed == expected
    assert "other" in hass.data[DOMAIN]
