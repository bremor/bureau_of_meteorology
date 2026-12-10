import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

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
    CONF_FORECAST_LOCATION,
    CONF_FORECASTS_BASENAME,
    CONF_FORECASTS_CREATE,
    CONF_FORECASTS_DAYS,
    CONF_FORECASTS_MONITORED,
    CONF_OBSERVATION_STATION,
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
from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError


@pytest.fixture
def entry_data():
    return {
        CONF_LATITUDE: -34.9,
        CONF_LONGITUDE: 138.6,
        CONF_PLACE_ID: "old-place",
        CONF_PLACE_NAME: "Location",
        CONF_WEATHER_NAME: "Home",
        CONF_OBSERVATION_STATION: "auto",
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
    entry.entry_id = "entry"
    entry.state = ConfigEntryState.LOADED
    entry.title = "Location"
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
        ("place", [CONF_PLACE_ID]),
        ("weather_name", [CONF_WEATHER_NAME, CONF_OBSERVATION_STATION]),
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
        CONF_OBSERVATION_STATION: "auto",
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
    menu = await flow.async_step_init()
    assert menu["type"] == FlowResultType.MENU

    for step, keys in [
        ("place_search", [CONF_PLACE_SEARCH]),
        ("place", [CONF_PLACE_ID]),
        ("weather_name", [CONF_WEATHER_NAME, CONF_OBSERVATION_STATION]),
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
async def test_options_station_selection_and_auto_reset(entry_data):
    flow = make_flow(entry_data, {CONF_OBSERVATION_STATION: "12345"})
    flow.location = {
        "id": entry_data[CONF_PLACE_ID],
        "name": "Location",
        "location_hierarchy": {
            "nearest": {"id": 11111, "name": "Nearest", "distance": 1000},
            "nearby": [{"id": "12345", "name": "Preferred", "distance": 2500}],
        },
    }
    result = await flow.async_step_weather_name()
    field = next(
        key
        for key in result["data_schema"].schema
        if key.schema == CONF_OBSERVATION_STATION
    )
    assert field.default() == "12345"
    choices = result["data_schema"].schema[field].container
    assert choices["12345"] == "Preferred (12345) — 2.5 km"
    assert "auto" in choices
    invalid = await flow.async_step_weather_name(
        {CONF_WEATHER_NAME: "Home", CONF_OBSERVATION_STATION: "99999"}
    )
    assert invalid["errors"] == {CONF_OBSERVATION_STATION: "bad_station"}
    await flow.async_step_weather_name(
        {CONF_WEATHER_NAME: "Home", CONF_OBSERVATION_STATION: "auto"}
    )
    assert flow.data[CONF_OBSERVATION_STATION] == "auto"
    assert entry_data[CONF_OBSERVATIONS_BASENAME] == "Station"


@pytest.fixture
def location_client(monkeypatch):
    client = AsyncMock()
    place = {
        "id": "old-place",
        "name": "Location",
        "coordinate": {"latitude": -34.8, "longitude": 138.7},
        "gridcells": {"forecast": {"x": 10, "y": 20}},
        "timezone": "Australia/Adelaide",
        "location_hierarchy": {"nearest": {"id": "12345", "name": "Nearest"}},
    }
    client.autocomplete_places.return_value = {"candidates": [place]}
    client.search_coordinates.return_value = {
        "place": {**place, "distance": 1000},
        "coordinate_information": {
            "gridcells": {"forecast": {"x": 11, "y": 21}},
            "timezone": "Australia/Adelaide",
        },
    }
    client.place_details.return_value = {"place": place}
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.config_flow.NewApiClient",
        lambda *_args: client,
    )
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.config_flow.async_get_clientsession",
        lambda _hass: None,
    )
    return client


@pytest.mark.asyncio
async def test_keep_existing_location_reuses_saved_coordinates(
    entry_data, location_client
):
    flow = make_flow(
        entry_data, {**entry_data, CONF_LATITUDE: -34.91, CONF_LONGITUDE: 138.61}
    )
    await flow.async_step_init()
    result = await flow.async_step_existing()
    assert result["step_id"] == "weather_name"
    location_client.autocomplete_places.assert_not_awaited()
    location_client.place_details.assert_awaited_once_with("old-place")
    assert flow.data[CONF_LATITUDE] == -34.91
    assert flow.data[CONF_LONGITUDE] == 138.61


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["coordinates", "zone"])
async def test_coordinate_and_zone_selection_resolve_without_suburb_search(
    entry_data, location_client, mode
):
    flow = make_flow(entry_data, {})
    flow.hass.states = SimpleNamespace(
        async_all=MagicMock(
            return_value=[
                SimpleNamespace(
                    entity_id="zone.home",
                    name="Home",
                    attributes={CONF_LATITUDE: -34.91, CONF_LONGITUDE: 138.61},
                ),
                SimpleNamespace(
                    entity_id="zone.invalid", name="Invalid", attributes={}
                ),
            ]
        )
    )
    await flow.async_step_init()
    result = await getattr(flow, f"async_step_{mode}")()
    assert result["step_id"] == mode
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    if mode == "coordinates":
        assert set(defaults) == {CONF_LATITUDE, CONF_LONGITUDE}
        assert defaults[CONF_LATITUDE] == entry_data[CONF_LATITUDE]
        assert defaults[CONF_LONGITUDE] == entry_data[CONF_LONGITUDE]
        invalid = await flow.async_step_coordinates(
            {CONF_LATITUDE: 91, CONF_LONGITUDE: 138.61}
        )
        assert invalid["errors"] == {"base": "bad_coordinates"}
        result = await flow.async_step_coordinates(
            {CONF_LATITUDE: -34.91, CONF_LONGITUDE: 138.61}
        )
    else:
        assert set(defaults) == {"location_zone"}
        assert defaults["location_zone"] == "zone.home"
        invalid = await flow.async_step_zone({"location_zone": "zone.invalid"})
        assert invalid["errors"] == {"base": "bad_coordinates"}
        result = await flow.async_step_zone({"location_zone": "zone.home"})
    assert result["step_id"] == "weather_name"
    location_client.autocomplete_places.assert_not_awaited()
    location_client.place_details.assert_awaited_once_with("old-place")
    location_client.search_coordinates.assert_awaited_once_with(-34.91, 138.61)
    assert flow.data[CONF_LATITUDE] == -34.91
    assert flow.data[CONF_LONGITUDE] == 138.61
    assert flow.data[CONF_PLACE_ID] == "old-place"


@pytest.mark.asyncio
async def test_initial_coordinate_defaults_use_ha_home(location_client):
    flow = ConfigFlow()
    flow.hass = MagicMock(spec=HomeAssistant)
    flow.hass.config = SimpleNamespace(
        latitude=-35.0, longitude=139.0, location_name="Home"
    )
    await flow.async_step_user()
    result = await flow.async_step_coordinates()
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults[CONF_LATITUDE] == -35.0
    assert defaults[CONF_LONGITUDE] == 139.0
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.1}
    )
    assert result["step_id"] == "weather_name"
    location_client.autocomplete_places.assert_not_awaited()
    location_client.place_details.assert_awaited_once_with("old-place")
    location_client.search_coordinates.assert_awaited_once_with(-35.1, 139.1)
    assert flow.data[CONF_LATITUDE] == -35.1
    assert flow.data[CONF_LONGITUDE] == 139.1


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [False, True])
async def test_location_menu_has_only_available_methods(
    entry_data, location_client, existing
):
    if existing:
        flow = make_flow(entry_data, {})
        result = await flow.async_step_init()
    else:
        flow = ConfigFlow()
        flow.hass = MagicMock(spec=HomeAssistant)
        flow.hass.config = SimpleNamespace(location_name="Home")
        result = await flow.async_step_user()
    assert result["type"] == FlowResultType.MENU
    expected = ["place_search", "coordinates", "zone"]
    if existing:
        expected.insert(0, "existing")
    assert list(result["menu_options"]) == expected
    assert {str(key) for key in result["data_schema"].schema} == {"next_step_id"}
    result = await flow.async_step_place_search()
    assert result["step_id"] == "place_search"
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {CONF_PLACE_SEARCH: "Location" if existing else ""}
    location_client.autocomplete_places.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["bad_location", "cannot_connect"])
async def test_coordinate_resolution_retry_preserves_coordinates(
    entry_data, location_client, error
):
    flow = make_flow(entry_data, {})
    await flow.async_step_init()
    response = location_client.search_coordinates.return_value
    if error == "bad_location":
        location_client.search_coordinates.return_value = {"place": None}
    else:
        location_client.search_coordinates.side_effect = BoMApiError(503, "example")
    coordinates = {CONF_LATITUDE: -34.91, CONF_LONGITUDE: 138.61}
    result = await flow.async_step_coordinates(coordinates)
    assert result["step_id"] == "coordinates"
    assert result["errors"] == {"base": error}
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == coordinates
    location_client.autocomplete_places.assert_not_awaited()
    location_client.search_coordinates.side_effect = None
    location_client.search_coordinates.return_value = response
    result = await flow.async_step_coordinates(coordinates)
    assert result["step_id"] == "weather_name"


@pytest.mark.asyncio
async def test_remote_grid_saved_and_kept(entry_data, location_client):
    flow = make_flow(entry_data, {})
    await flow.async_step_init()
    response = location_client.search_coordinates.return_value
    response["place"]["distance"] = 12001
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -34.91, CONF_LONGITUDE: 138.61}
    )
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_FORECAST_LOCATION] == response["coordinate_information"]
    flow = make_flow(entry_data, flow.data)
    await flow.async_step_init()
    result = await flow.async_step_existing()
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_FORECAST_LOCATION] == response["coordinate_information"]
    location_client.search_coordinates.assert_awaited_once_with(-34.91, 138.61)


@pytest.mark.asyncio
async def test_named_place_selection_does_not_use_coordinate_search(location_client):
    flow = ConfigFlow()
    flow.hass = MagicMock(spec=HomeAssistant)
    flow.hass.config = SimpleNamespace(location_name="Home")
    await flow.async_step_user()
    result = await flow.async_step_place_search({CONF_PLACE_SEARCH: "Location"})
    assert result["step_id"] == "place"
    result = await flow.async_step_place({CONF_PLACE_ID: "old-place"})
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_LATITUDE] == -34.8
    assert flow.data[CONF_LONGITUDE] == 138.7
    assert CONF_FORECAST_LOCATION not in flow.data
    location_client.search_coordinates.assert_not_awaited()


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
@pytest.mark.parametrize(
    ("step", "user_input"),
    [
        (
            "sensors_create",
            {
                CONF_OBSERVATIONS_CREATE: False,
                CONF_FORECASTS_CREATE: False,
                CONF_WARNINGS_CREATE: False,
            },
        ),
        (
            "observations_monitored",
            {
                CONF_OBSERVATIONS_BASENAME: "Station",
                CONF_OBSERVATIONS_MONITORED: ["temp"],
            },
        ),
        (
            "forecasts_monitored",
            {
                CONF_FORECASTS_BASENAME: "Forecast",
                CONF_FORECASTS_MONITORED: ["temp_max"],
                CONF_FORECASTS_DAYS: 5,
            },
        ),
        ("warnings_basename", {CONF_WARNINGS_BASENAME: "Warnings"}),
    ],
)
async def test_options_flow_reloads_entry_that_is_not_loaded(
    entry_data, state, reloads, step, user_input
):
    flow = make_flow(entry_data, {})
    flow._config_entry.state = state
    flow.hass.config_entries = MagicMock()
    flow.data = {
        **entry_data,
        CONF_FORECASTS_CREATE: False,
        CONF_WARNINGS_CREATE: False,
    }

    result = await getattr(flow, f"async_step_{step}")(user_input)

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


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", [None, "auto", "12345", "unknown"])
async def test_initial_station_form_validates_and_saves_selection(selection):
    flow = ConfigFlow()
    flow.data = {}
    flow.location = {
        "name": "Location",
        "location_hierarchy": {"nearest": {"id": "12345", "name": "Station"}},
    }
    result = await flow.async_step_weather_name()
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {CONF_WEATHER_NAME: "Location", CONF_OBSERVATION_STATION: "auto"}
    user_input = {CONF_WEATHER_NAME: "Home"}
    if selection is not None:
        user_input[CONF_OBSERVATION_STATION] = selection
    result = await flow.async_step_weather_name(user_input)
    if selection == "unknown":
        assert result["errors"] == {CONF_OBSERVATION_STATION: "bad_station"}
        assert flow.data == {}
    else:
        assert result["step_id"] == "sensors_create"
        assert flow.data[CONF_OBSERVATION_STATION] == (selection or "auto")
        assert flow.data[CONF_WEATHER_NAME] == "Home"
