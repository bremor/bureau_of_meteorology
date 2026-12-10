"""Config entry setup must be retried when BOM cannot be reached."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology.const import (
    COLLECTOR,
    CONF_FORECAST_LOCATION,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    DOMAIN,
    UPDATE_LISTENER,
)
from custom_components.bureau_of_meteorology.PyBoM import (
    new_collector as collector_module,
)
from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError


def update_entry(entry, *, data=None, options=None):
    if data is not None:
        entry.data = data
    if options is not None:
        entry.options = options


class FakeCoordinator:
    def __init__(self, hass, collector):
        self.hass = hass
        self.collector = collector

    async def async_refresh(self):
        await self.collector.async_update()


@pytest.fixture
def setup_env(monkeypatch):
    monkeypatch.setattr(integration, "async_get_clientsession", lambda _hass: object())
    monkeypatch.setattr(integration, "BomDataUpdateCoordinator", FakeCoordinator)
    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_update_entry=MagicMock(side_effect=update_entry),
        ),
    )
    entry = SimpleNamespace(
        entry_id="entry",
        data={
            CONF_LATITUDE: -37.81,
            CONF_LONGITUDE: 144.96,
            CONF_PLACE_ID: "melbourne",
            CONF_PLACE_NAME: "Melbourne",
        },
        options={},
        title="Melbourne",
        add_update_listener=MagicMock(),
    )
    return hass, entry


@pytest.mark.asyncio
async def test_setup_entry_raises_not_ready_when_bom_unreachable(
    setup_env, monkeypatch
):
    hass, entry = setup_env

    async def offline(_self):
        raise BoMApiError(503, "https://api.bom.gov.au")

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", offline)

    with pytest.raises(ConfigEntryNotReady):
        await integration.async_setup_entry(hass, entry)

    hass.config_entries.async_forward_entry_setups.assert_not_awaited()
    assert entry.entry_id not in hass.data.get(DOMAIN, {})


@pytest.mark.asyncio
async def test_migrate_entry_advances_version_without_changing_user_settings(setup_env):
    hass, entry = setup_env
    entry.version = 2
    entry.data["observations_basename"] = "Station"
    entry.data["forecasts_monitored"] = ["temp_max"]

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 3
    assert entry.data["observations_basename"] == "Station"
    assert entry.data["forecasts_monitored"] == ["temp_max"]


class ModernConfigEntry(SimpleNamespace):
    """Entry that, like current Home Assistant, refuses direct version writes."""

    def __setattr__(self, name, value):
        if name == "version" and "version" in self.__dict__:
            raise AttributeError("version cannot be changed directly")
        super().__setattr__(name, value)


@pytest.mark.asyncio
async def test_migrate_entry_passes_version_to_update_entry_on_current_ha(
    setup_env,
):
    hass, _ = setup_env
    entry = ModernConfigEntry(
        version=1,
        data={"forecasts_basename": "Home", "observations_basename": "Station"},
    )

    def modern_update_entry(entry, *, data=None, version=None):
        if data is not None:
            entry.data = data
        if version is not None:
            entry.__dict__["version"] = version

    hass.config_entries.async_update_entry = MagicMock(side_effect=modern_update_entry)

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 3
    assert entry.data["weather_name"] == "Home"
    assert entry.data["observations_basename"] == "Station"


@pytest.mark.asyncio
async def test_setup_entry_forwards_platforms_when_location_data_loaded(
    setup_env, monkeypatch
):
    hass, entry = setup_env

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)

    assert await integration.async_setup_entry(hass, entry) is True

    hass.config_entries.async_forward_entry_setups.assert_awaited_once()
    assert hass.data[DOMAIN][entry.entry_id][COLLECTOR].locations_data is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [False, True])
async def test_setup_resolves_saved_coordinates_without_place(
    setup_env, monkeypatch, remote
):
    hass, entry = setup_env
    entry.data.pop(CONF_PLACE_ID)
    entry.data.pop(CONF_PLACE_NAME)
    place = {
        "id": "migrated-place",
        "name": "Melbourne",
        "coordinate": {"latitude": -37.82, "longitude": 144.95},
    }
    override = (
        {
            "gridcells": {"forecast": {"x": 3, "y": 4}},
            "timezone": "Australia/Melbourne",
        }
        if remote
        else None
    )
    resolver = AsyncMock(return_value=(place, override))
    monkeypatch.setattr(integration, "resolve_coordinates", resolver)

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)

    assert await integration.async_setup_entry(hass, entry) is True
    assert entry.data[CONF_PLACE_ID] == "migrated-place"
    assert entry.data[CONF_PLACE_NAME] == "Melbourne"
    assert entry.data[CONF_LATITUDE] == -37.81
    assert entry.data[CONF_LONGITUDE] == 144.96
    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert (collector.latitude, collector.longitude) == (-37.81, 144.96)
    assert entry.data.get(CONF_FORECAST_LOCATION) == override
    assert collector.forecast_location == override
    assert resolver.await_args.args[1:] == (-37.81, 144.96)
    assert resolver.await_args.args[0] is collector.client


@pytest.mark.asyncio
async def test_setup_rejects_unresolved_coordinates(setup_env, monkeypatch):
    hass, entry = setup_env
    entry.data.pop(CONF_PLACE_ID)
    entry.data.pop(CONF_PLACE_NAME)
    monkeypatch.setattr(
        integration,
        "resolve_coordinates",
        AsyncMock(side_effect=ValueError("No place")),
    )
    with pytest.raises(
        ConfigEntryNotReady, match="Unable to resolve the saved coordinates"
    ):
        await integration.async_setup_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_not_called()
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.asyncio
async def test_unload_preserves_configured_unique_ids_and_removes_deselected(
    setup_env, monkeypatch
):
    hass, entry = setup_env
    entry.data.update(
        {
            "observations_create": True,
            "observations_basename": "Station",
            "observations_monitored": ["temp", "humidity"],
            "forecasts_create": True,
            "forecasts_basename": "Forecast",
            "forecasts_days": 1,
            "forecasts_monitored": ["temp_max", "now_now_label"],
            "warnings_create": True,
            "warnings_basename": "Alerts",
            "weather_name": "Home",
        }
    )
    entry.options = {"observations_monitored": ["temp"]}
    listener = MagicMock()
    hass.data[DOMAIN] = {entry.entry_id: {UPDATE_LISTENER: listener}}
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    registry = SimpleNamespace(async_remove=MagicMock())
    entities = [
        SimpleNamespace(entity_id="sensor.my_custom_name", unique_id="Station_temp"),
        SimpleNamespace(
            entity_id="sensor.disabled",
            unique_id="Forecast_0_temp_max",
            disabled_by="user",
        ),
        SimpleNamespace(entity_id="sensor.tomorrow", unique_id="Forecast_1_temp_max"),
        SimpleNamespace(
            entity_id="sensor.today_label", unique_id="Forecast_now_now_label"
        ),
        SimpleNamespace(entity_id="sensor.alerts", unique_id="Alerts_warnings"),
        SimpleNamespace(entity_id="weather.custom", unique_id="Home"),
        SimpleNamespace(entity_id="weather.custom_hourly", unique_id="Home_hourly"),
        SimpleNamespace(entity_id="sensor.old_humidity", unique_id="Station_humidity"),
        SimpleNamespace(entity_id="sensor.old_day", unique_id="Forecast_2_temp_max"),
    ]
    monkeypatch.setattr(integration.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _registry, _id: entities,
    )

    assert await integration.async_unload_entry(hass, entry) is True

    assert {
        call.kwargs["entity_id"] for call in registry.async_remove.call_args_list
    } == {
        "sensor.old_humidity",
        "sensor.old_day",
    }
    listener.assert_called_once()
    assert entry.entry_id not in hass.data[DOMAIN]


@pytest.mark.asyncio
async def test_unload_preserves_warning_using_forecast_basename_fallback(
    setup_env, monkeypatch
):
    hass, entry = setup_env
    entry.data.update({"warnings_create": True, "forecasts_basename": "Forecast"})
    hass.data[DOMAIN] = {entry.entry_id: {UPDATE_LISTENER: MagicMock()}}
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    registry = SimpleNamespace(async_remove=MagicMock())
    entities = [
        SimpleNamespace(entity_id="sensor.custom_alerts", unique_id="Forecast_warnings")
    ]
    monkeypatch.setattr(integration.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _registry, _id: entities,
    )

    assert await integration.async_unload_entry(hass, entry) is True
    registry.async_remove.assert_not_called()


@pytest.mark.asyncio
async def test_unload_failure_leaves_registry_and_listener_untouched(
    setup_env, monkeypatch
):
    hass, entry = setup_env
    listener = MagicMock()
    hass.data[DOMAIN] = {entry.entry_id: {UPDATE_LISTENER: listener}}
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
    registry_get = MagicMock()
    monkeypatch.setattr(integration.er, "async_get", registry_get)

    assert await integration.async_unload_entry(hass, entry) is False

    registry_get.assert_not_called()
    listener.assert_not_called()
    assert entry.entry_id in hass.data[DOMAIN]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "expected"),
    [({}, "12345"), ({"observation_station": "auto"}, "auto")],
)
async def test_setup_uses_station_option_before_entry_data(
    setup_env, monkeypatch, options, expected
):
    hass, entry = setup_env
    entry.data["observation_station"] = "12345"
    entry.options = options

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry)
    assert hass.data[DOMAIN][entry.entry_id][COLLECTOR].station_id == expected
