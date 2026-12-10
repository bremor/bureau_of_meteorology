import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bureau_of_meteorology.config_flow import ConfigFlow
from custom_components.bureau_of_meteorology.const import (
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATIONS_BASENAME,
    CONF_OBSERVATIONS_CREATE,
    CONF_OBSERVATIONS_MONITORED,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    CONF_PLACE_SEARCH,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
)


@pytest.fixture
def entry_data():
    return {
        CONF_LATITUDE: -34.9,
        CONF_LONGITUDE: 138.6,
        CONF_PLACE_ID: "old-place",
        CONF_PLACE_NAME: "Location",
        CONF_WEATHER_NAME: "Home",
        CONF_OBSERVATIONS_CREATE: True,
        CONF_FORECASTS_CREATE: True,
        CONF_WARNINGS_CREATE: True,
        CONF_OBSERVATIONS_BASENAME: "Station",
        CONF_OBSERVATIONS_MONITORED: ["temp"],
        CONF_FORECASTS_BASENAME: "Forecast",
        CONF_FORECASTS_MONITORED: ["temp_max"],
        CONF_FORECASTS_DAYS: 5,
        CONF_WARNINGS_BASENAME: "Warnings",
    }


def make_flow(data, options):
    entry = MagicMock(spec=ConfigEntry)
    entry.data = data
    entry.options = options
    entry.title = "Location"
    entry.entry_id = "entry"
    entry.state = ConfigEntryState.LOADED
    flow = ConfigFlow.async_get_options_flow(entry)
    flow.hass = MagicMock(spec=HomeAssistant)
    flow.hass.config = SimpleNamespace(latitude=-35.0, longitude=139.0)
    flow.location = {
        "name": "Location",
        "location_hierarchy": {
            "nearest": {"name": "Weather station"},
        },
    }
    flow._place_candidates = [
        {
            "id": "new-place",
            "name": "Location",
            "state": "SA",
            "coordinate": {"latitude": -34.9, "longitude": 138.6},
        }
    ]
    return flow


def test_cloud_polling_is_declared_in_manifest():
    manifest_path = (
        ROOT / "custom_components" / "bureau_of_meteorology" / "manifest.json"
    )
    manifest = json.loads(manifest_path.read_text())

    assert manifest["iot_class"] == "cloud_polling"
    assert "CONNECTION_CLASS" not in ConfigFlow.__dict__


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["data", "options", "fallback"])
@pytest.mark.parametrize(
    ("step", "keys"),
    [
        ("init", [CONF_PLACE_SEARCH]),
        ("place", [CONF_PLACE_ID]),
        ("weather_name", [CONF_WEATHER_NAME]),
        (
            "sensors_create",
            [CONF_OBSERVATIONS_CREATE, CONF_FORECASTS_CREATE, CONF_WARNINGS_CREATE],
        ),
        (
            "observations_monitored",
            [CONF_OBSERVATIONS_BASENAME, CONF_OBSERVATIONS_MONITORED],
        ),
        (
            "forecasts_monitored",
            [CONF_FORECASTS_BASENAME, CONF_FORECASTS_MONITORED, CONF_FORECASTS_DAYS],
        ),
        ("warnings_basename", [CONF_WARNINGS_BASENAME]),
    ],
)
async def test_options_forms_use_entry_defaults(entry_data, source, step, keys):
    options = {
        **entry_data,
        CONF_LATITUDE: -33.8,
        CONF_LONGITUDE: 151.2,
        CONF_WEATHER_NAME: "Updated home",
        CONF_OBSERVATIONS_CREATE: False,
        CONF_FORECASTS_CREATE: False,
        CONF_WARNINGS_CREATE: False,
        CONF_OBSERVATIONS_BASENAME: "Updated station",
        CONF_OBSERVATIONS_MONITORED: ["humidity"],
        CONF_FORECASTS_BASENAME: "Updated forecast",
        CONF_FORECASTS_MONITORED: ["temp_min"],
        CONF_FORECASTS_DAYS: 3,
        CONF_WARNINGS_BASENAME: "Updated warnings",
        CONF_PLACE_NAME: "Updated location",
        CONF_PLACE_SEARCH: "Updated location",
    }
    fallback = {
        CONF_PLACE_SEARCH: "Location",
        CONF_WEATHER_NAME: "Location",
        CONF_OBSERVATIONS_CREATE: True,
        CONF_FORECASTS_CREATE: True,
        CONF_WARNINGS_CREATE: True,
        CONF_OBSERVATIONS_BASENAME: "Weather station",
        CONF_OBSERVATIONS_MONITORED: None,
        CONF_FORECASTS_BASENAME: "Location",
        CONF_FORECASTS_MONITORED: None,
        CONF_FORECASTS_DAYS: 0,
        CONF_WARNINGS_BASENAME: "Location",
    }
    flow = make_flow(
        {} if source == "fallback" else entry_data,
        options if source == "options" else {},
    )

    result = await getattr(flow, f"async_step_{step}")()

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == step
    expected = {"data": entry_data, "options": options, "fallback": fallback}[source]
    if step == "place":
        assert [key.schema for key in result["data_schema"].schema] == keys
        return
    if step == "init" and source == "data":
        expected[CONF_PLACE_SEARCH] = entry_data[CONF_PLACE_NAME]
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {key: expected[key] for key in keys}


@pytest.mark.asyncio
async def test_options_flow_completes_without_changing_entry_data(
    entry_data, monkeypatch
):
    original_data = entry_data.copy()
    flow = make_flow(entry_data, {})

    class FakeApiClient:
        async def autocomplete_places(self, _query):
            return {"candidates": flow._place_candidates}

        async def place_details(self, _place_id):
            return {
                "place": {
                    "id": "new-place",
                    "name": "Location",
                    "coordinate": {"latitude": -34.9, "longitude": 138.6},
                    "location_hierarchy": {"nearest": {"name": "Weather station"}},
                }
            }

    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.config_flow.NewApiClient",
        lambda *_args: FakeApiClient(),
    )
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.config_flow.async_get_clientsession",
        lambda _hass: None,
    )
    flow.hass.config.location_name = "Location"
    submitted = {}

    for step, keys in [
        ("init", [CONF_PLACE_SEARCH]),
        ("place", [CONF_PLACE_ID]),
        ("weather_name", [CONF_WEATHER_NAME]),
        (
            "sensors_create",
            [CONF_OBSERVATIONS_CREATE, CONF_FORECASTS_CREATE, CONF_WARNINGS_CREATE],
        ),
        (
            "observations_monitored",
            [CONF_OBSERVATIONS_BASENAME, CONF_OBSERVATIONS_MONITORED],
        ),
        (
            "forecasts_monitored",
            [CONF_FORECASTS_BASENAME, CONF_FORECASTS_MONITORED, CONF_FORECASTS_DAYS],
        ),
        ("warnings_basename", [CONF_WARNINGS_BASENAME]),
    ]:
        user_input = {
            key: (
                "Location"
                if key == CONF_PLACE_SEARCH
                else "new-place"
                if key == CONF_PLACE_ID
                else entry_data[key]
            )
            for key in keys
        }
        if CONF_PLACE_SEARCH not in user_input:
            submitted.update(user_input)
        result = await getattr(flow, f"async_step_{step}")(user_input)
        assert not result.get("errors")

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        **submitted,
        CONF_PLACE_ID: "new-place",
        CONF_PLACE_NAME: "Location",
        CONF_LATITUDE: -34.9,
        CONF_LONGITUDE: 138.6,
    }
    assert entry_data == original_data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "reloads"),
    [
        (ConfigEntryState.SETUP_RETRY, True),
        (ConfigEntryState.SETUP_ERROR, True),
        (ConfigEntryState.NOT_LOADED, True),
        (ConfigEntryState.LOADED, False),
        (ConfigEntryState.MIGRATION_ERROR, False),
        (ConfigEntryState.SETUP_IN_PROGRESS, False),
        (ConfigEntryState.FAILED_UNLOAD, False),
    ],
)
async def test_options_flow_reloads_entry_that_is_not_loaded(
    entry_data, state, reloads
):
    flow = make_flow(entry_data, {})
    flow._config_entry.state = state
    flow.hass.config_entries = MagicMock()
    flow.data = {**entry_data, CONF_WARNINGS_CREATE: False}

    result = await flow.async_step_forecasts_monitored(
        {
            CONF_FORECASTS_BASENAME: "Forecast",
            CONF_FORECASTS_MONITORED: ["temp_max"],
            CONF_FORECASTS_DAYS: 5,
        }
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    if reloads:
        flow.hass.config_entries.async_update_entry.assert_called_once_with(
            flow._config_entry, options=result["data"]
        )
        flow._config_entry.async_cancel_retry_setup.assert_called_once_with()
        flow.hass.config_entries.async_reload.assert_called_once_with("entry")
        flow.hass.async_create_task.assert_called_once()
    else:
        flow.hass.config_entries.async_update_entry.assert_not_called()
        flow._config_entry.async_cancel_retry_setup.assert_not_called()
        flow.hass.async_create_task.assert_not_called()
