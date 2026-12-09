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
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    DOMAIN,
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
async def test_setup_migrates_an_unambiguous_saved_location(setup_env, monkeypatch):
    hass, entry = setup_env
    entry.data.pop(CONF_PLACE_ID)
    entry.data.pop(CONF_PLACE_NAME)
    place = {
        "id": "migrated-place",
        "name": "Melbourne",
        "coordinate": {"latitude": -37.81, "longitude": 144.96},
    }
    monkeypatch.setattr(
        integration,
        "search_places",
        AsyncMock(return_value=[place]),
    )

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)

    assert await integration.async_setup_entry(hass, entry) is True
    assert entry.data[CONF_PLACE_ID] == "migrated-place"
    assert entry.data[CONF_PLACE_NAME] == "Melbourne"


@pytest.mark.asyncio
async def test_setup_requires_manual_place_selection_when_match_is_ambiguous(
    setup_env, monkeypatch
):
    hass, entry = setup_env
    entry.data.pop(CONF_PLACE_ID)
    entry.data.pop(CONF_PLACE_NAME)
    candidates = [
        {
            "id": "place-one",
            "name": "Melbourne City",
            "coordinate": {"latitude": -37.81, "longitude": 144.96},
        },
        {
            "id": "place-two",
            "name": "Melbourne Central",
            "coordinate": {"latitude": -37.811, "longitude": 144.961},
        },
    ]
    monkeypatch.setattr(
        integration,
        "search_places",
        AsyncMock(return_value=candidates),
    )

    with pytest.raises(ConfigEntryNotReady, match="Choose the matching BoM place"):
        await integration.async_setup_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_not_called()
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()
