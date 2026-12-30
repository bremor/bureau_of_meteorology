"""Exercise shared warning activity, availability and binary platform wiring."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology import binary_sensor
from custom_components.bureau_of_meteorology.const import (
    COLLECTOR,
    CONF_FORECASTS_BASENAME,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
    DOMAIN,
)
from custom_components.bureau_of_meteorology.entry_settings import expected_entity_keys


def _data():
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={"data": [{"id": "synthetic-1"}]},
        async_update=AsyncMock(return_value={"warnings": 1}),
    )
    coordinator = SimpleNamespace(
        collector=collector,
        last_update_success=True,
        active_warning_snapshot=[{"id": "synthetic-1"}],
        synthetic_cap_enabled=False,
        synthetic_cap_snapshot=None,
    )
    return {COLLECTOR: collector, COORDINATOR: coordinator}


@pytest.mark.parametrize(
    ("data", "options", "expected"),
    [
        ({CONF_WARNINGS_CREATE: True, CONF_WARNINGS_BASENAME: "Home"}, {}, "Home"),
        ({CONF_WARNINGS_CREATE: True, CONF_FORECASTS_BASENAME: "Legacy"}, {}, "Legacy"),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNINGS_BASENAME: "Old"},
            {CONF_WARNINGS_BASENAME: "New"},
            "New",
        ),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNINGS_BASENAME: "Home"},
            {CONF_WARNINGS_CREATE: False},
            None,
        ),
        ({CONF_WARNINGS_CREATE: False}, {}, None),
        ({CONF_WARNINGS_CREATE: True}, {}, None),
        ({}, {}, None),
    ],
)
@pytest.mark.asyncio
async def test_binary_setup_matches_registry(data, options, expected):
    entry = SimpleNamespace(entry_id="entry-1", data=data, options=options)
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: _data()}})
    add = Mock()
    await binary_sensor.async_setup_entry(hass, entry, add)
    keys = {key for key in expected_entity_keys(entry) if key[0] == "binary_sensor"}
    if expected is None:
        add.assert_not_called()
        assert not keys
        return
    add.assert_called_once()
    (entity,) = add.call_args.args[0]
    assert entity.unique_id == f"{expected}_active_warnings"
    assert entity.name == f"{expected} Active Warnings"
    assert entity.device_info["identifiers"] == {(DOMAIN, expected)}
    assert entity.should_poll is False
    assert keys == {("binary_sensor", entity.unique_id)}


@pytest.mark.asyncio
async def test_coordinator_snapshot_refresh_failure_clear_and_expiry(monkeypatch):
    hass_data = _data()
    collector = hass_data[COLLECTOR]
    coordinator = hass_data[COORDINATOR]
    entity = binary_sensor.ActiveWarningsBinarySensor(hass_data, "Home")
    clock = Mock(return_value=1798347600.0)
    monkeypatch.setattr(integration, "time", clock)

    async def refresh():
        return await integration.BomDataUpdateCoordinator._async_refresh_data(
            coordinator
        )

    assert await refresh() == {"warnings": 1}
    assert entity.available is True
    assert entity.is_on is True
    assert entity.is_on is True
    clock.assert_called_once()
    assert collector.async_update.await_count == 1

    collector.warnings_update_success = False
    await refresh()
    assert entity.available is False
    assert entity.is_on is None
    assert coordinator.active_warning_snapshot is None

    collector.warnings_update_success = True
    collector.warnings_data = {"data": [{}]}
    await refresh()
    assert entity.available is False

    collector.warnings_data = {"data": []}
    await refresh()
    assert entity.available is True
    assert entity.is_on is False

    collector.warnings_data = {
        "data": [{"id": "synthetic-1", "expiry_time": "2026-12-27T05:00:00Z"}]
    }
    # Expiry is evaluated only on coordinator refresh, not property reads.
    clock.return_value = 1798347599.0
    await refresh()
    assert entity.is_on is True
    clock.return_value = 1798347600.0
    assert entity.is_on is True
    await refresh()
    assert entity.is_on is False

    coordinator.last_update_success = False
    assert entity.available is False
    assert entity.is_on is None
    coordinator.last_update_success = True
    collector.last_update_success = False
    await refresh()
    assert entity.available is False
    assert entity.is_on is None


def test_entries_have_independent_snapshots():
    first = _data()
    second = _data()
    first[COORDINATOR].active_warning_snapshot = []
    assert binary_sensor.ActiveWarningsBinarySensor(first, "First").is_on is False
    assert binary_sensor.ActiveWarningsBinarySensor(second, "Second").is_on is True
