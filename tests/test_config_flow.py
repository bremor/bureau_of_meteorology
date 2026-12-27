import json
import sys
from copy import deepcopy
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
    CONF_AUTOMATIC_STATION,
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
    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_BASENAME,
    CONF_WARNINGS_CREATE,
    CONF_WEATHER_NAME,
)
from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    PLACE_AUTOCOMPLETE_FILTER,
    BoMApiError,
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
        CONF_SYNTHETIC_CAP_ALERTS_CREATE: False,
        CONF_WARNING_ENRICHMENT: False,
        CONF_WARNING_IMAGE_CACHE: False,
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
    flow._station_candidates = {}
    flow._place_query = options.get(
        CONF_PLACE_NAME, data.get(CONF_PLACE_NAME, "Location")
    )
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
        (
            "warnings_basename",
            [
                CONF_WARNINGS_BASENAME,
                CONF_WARNING_ENRICHMENT,
                CONF_SYNTHETIC_CAP_ALERTS_CREATE,
            ],
        ),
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
        CONF_SYNTHETIC_CAP_ALERTS_CREATE: True,
        CONF_WARNING_ENRICHMENT: True,
        CONF_WARNING_IMAGE_CACHE: True,
        CONF_PLACE_NAME: "Updated location",
        CONF_PLACE_SEARCH: "Updated location",
        CONF_OBSERVATION_STATION: "auto",
    }
    fallback = {
        CONF_PLACE_SEARCH: "Location",
        CONF_OBSERVATION_STATION: "auto",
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
        CONF_SYNTHETIC_CAP_ALERTS_CREATE: False,
        CONF_WARNING_ENRICHMENT: False,
        CONF_WARNING_IMAGE_CACHE: False,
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
    if source == "data":
        expected = {
            **expected,
            CONF_PLACE_SEARCH: entry_data[CONF_PLACE_NAME],
            CONF_OBSERVATION_STATION: "auto",
        }
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {key: expected[key] for key in keys}


@pytest.mark.asyncio
async def test_options_flow_completes_without_changing_entry_data(
    entry_data, monkeypatch
):
    original_data = entry_data.copy()
    flow = make_flow(entry_data, {})

    client = mock_location_client(flow, monkeypatch)
    await flow.async_step_init()
    flow.hass.config.location_name = "Location"
    submitted = {}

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
        (
            "warnings_basename",
            [
                CONF_WARNINGS_BASENAME,
                CONF_WARNING_ENRICHMENT,
                CONF_SYNTHETIC_CAP_ALERTS_CREATE,
            ],
        ),
    ]:
        user_input = {
            key: (
                "Location"
                if key == CONF_PLACE_SEARCH
                else "new-place"
                if key == CONF_PLACE_ID
                else "auto"
                if key == CONF_OBSERVATION_STATION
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
        CONF_WARNING_IMAGE_CACHE: False,
        CONF_PLACE_ID: "new-place",
        CONF_PLACE_NAME: "Location",
        CONF_LATITUDE: -34.9,
        CONF_LONGITUDE: 138.6,
        CONF_FORECAST_LOCATION: GRID,
        CONF_AUTOMATIC_STATION: "auto",
    }
    client.daily_forecasts.assert_awaited_once_with(1, 2, "Australia/Adelaide")
    client.latest_observations_list.assert_awaited_once_with(["123", "456"])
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


GRID = {
    "gridcells": {"forecast": {"x": 1, "y": 2}},
    "timezone": "Australia/Adelaide",
}
COORDINATE_GRID = {
    "gridcells": {"forecast": {"x": 3, "y": 4}},
    "timezone": "Australia/Adelaide",
}


def mock_location_client(flow, monkeypatch, place_id="new-place"):
    """Use the real resolution and validation helpers with mocked API payloads."""
    client = AsyncMock()
    place = {
        "id": place_id,
        "name": "Location",
        "coordinate": {"latitude": -34.9, "longitude": 138.6},
        **GRID,
        "location_hierarchy": {
            "nearest": {"id": "123", "name": "Nearest", "distance": 500},
            "nearby": [{"id": "456", "name": "Alternative", "distance": 2500}],
        },
    }
    client.autocomplete_places.return_value = {"candidates": flow._place_candidates}
    client.place_details.return_value = {"place": place}
    client.search_coordinates.return_value = {
        "place": {"id": place_id, "distance": 13000},
        "coordinate_information": COORDINATE_GRID,
    }
    client.daily_forecasts.return_value = {
        "fcst": {"daily": [{"date_utc": "2026-12-10"}]},
    }
    client.hourly_forecasts.return_value = {
        "fcst": [{"1hourly": [{"time_utc": "2026-12-10T00:00:00Z"}]}],
    }
    client.latest_observations_list.return_value = {
        "obs_list": [
            {
                "stn": {"identity": {"bom_stn_num": station}},
                "obs": {
                    "datetime_utc": "2026-12-10T00:00:00Z",
                    "temp": {"dry_bulb_1min_cel": 20},
                },
            }
            for station in (123, 456)
        ]
    }
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.observation_stations.time.time",
        lambda: 1796860800.0,
    )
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
@pytest.mark.parametrize("existing", [True, False])
async def test_location_menu(entry_data, monkeypatch, existing):
    flow = make_flow(entry_data if existing else {}, {})
    client = mock_location_client(flow, monkeypatch)
    result = await flow.async_step_init()
    assert result["type"] == FlowResultType.MENU
    assert list(result["menu_options"]) == (
        (["existing"] if existing else []) + ["place_search", "coordinates", "zone"]
    )
    assert client.mock_calls == []


@pytest.mark.asyncio
async def test_setup_coordinate_selection(entry_data, monkeypatch):
    options = make_flow(entry_data, {})
    client = mock_location_client(options, monkeypatch)
    flow = ConfigFlow()
    flow.hass = options.hass
    result = await flow.async_step_user()
    assert result["type"] == FlowResultType.MENU
    assert "existing" not in result["menu_options"]
    result = await flow.async_step_coordinates()
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults == {CONF_LATITUDE: -35.0, CONF_LONGITUDE: 139.0}
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_LATITUDE] == -35.1
    assert flow.data[CONF_LONGITUDE] == 139.2
    assert flow.data[CONF_FORECAST_LOCATION] == COORDINATE_GRID
    client.search_coordinates.assert_awaited_once_with(-35.1, 139.2)
    client.daily_forecasts.assert_awaited_once_with(3, 4, "Australia/Adelaide")
    result = await flow.async_step_weather_name(
        {CONF_WEATHER_NAME: "Home", CONF_OBSERVATION_STATION: "456"}
    )
    assert result["step_id"] == "sensors_create"
    assert flow.data[CONF_OBSERVATION_STATION] == "456"
    result = await flow.async_step_sensors_create(
        {
            CONF_OBSERVATIONS_CREATE: False,
            CONF_FORECASTS_CREATE: False,
            CONF_WARNINGS_CREATE: False,
        }
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_OBSERVATION_STATION] == "456"


@pytest.mark.asyncio
async def test_existing_coordinates_grid_and_preference(entry_data, monkeypatch):
    data = {
        **entry_data,
        CONF_LATITUDE: -35.2,
        CONF_LONGITUDE: 139.3,
        CONF_FORECAST_LOCATION: COORDINATE_GRID,
        CONF_OBSERVATION_STATION: "999",
    }
    flow = make_flow(data, {})
    client = mock_location_client(flow, monkeypatch, place_id="old-place")
    await flow.async_step_init()
    result = await flow.async_step_existing()
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_LATITUDE] == -35.2
    assert flow.data[CONF_LONGITUDE] == 139.3
    assert flow.data[CONF_FORECAST_LOCATION] == COORDINATE_GRID
    assert flow.data[CONF_OBSERVATION_STATION] == "999"
    assert "saved station" in flow._station_choices()["999"]
    client.search_coordinates.assert_not_awaited()
    client.daily_forecasts.assert_awaited_once_with(3, 4, "Australia/Adelaide")


@pytest.mark.asyncio
async def test_zone_coordinates_snapshotted(entry_data, monkeypatch):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    zone = SimpleNamespace(
        entity_id="zone.home",
        name="Home",
        attributes={CONF_LATITUDE: -35.5, CONF_LONGITUDE: 139.5},
    )
    flow.hass.states = MagicMock()
    flow.hass.states.async_all.return_value = [zone]
    await flow.async_step_init()
    result = await flow.async_step_zone({"location_zone": "zone.home"})
    assert result["step_id"] == "weather_name"
    zone.attributes[CONF_LATITUDE] = -36.0
    assert flow.data[CONF_LATITUDE] == -35.5
    assert "location_zone" not in flow.data
    client.search_coordinates.assert_awaited_once_with(-35.5, 139.5)


@pytest.mark.asyncio
async def test_confirmed_404_excluded_from_new_station_choices(entry_data, monkeypatch):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    client.latest_observations_list.return_value["obs_list"].pop(0)
    client.latest_observations.side_effect = BoMApiError(404, "station")
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )
    assert result["step_id"] == "weather_name"
    assert list(flow._station_choices()) == ["auto", "456"]
    assert flow.data[CONF_AUTOMATIC_STATION] == "456"
    assert flow.data[CONF_OBSERVATION_STATION] == "auto"
    assert flow._station_choices()["auto"] == "Automatic — Alternative (456) — 2.5 km"
    assert "2.5 km" in flow._station_choices()["456"]
    client.latest_observations.assert_awaited_once_with("123")


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["daily_forecasts", "latest_observations_list"])
async def test_failed_validation_does_not_save_entry(
    entry_data, monkeypatch, endpoint, caplog
):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    getattr(client, endpoint).side_effect = BoMApiError(503, "unavailable")
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )
    assert result["step_id"] == "coordinates"
    assert result["errors"] == {"base": "cannot_connect"}
    assert "BoM API request to unavailable returned HTTP 503" in caplog.text
    assert flow.data == {}
    assert flow._config_entry.data == entry_data
    assert flow._config_entry.options == {}


@pytest.mark.asyncio
async def test_invalid_coordinates_and_zone_do_not_call_api(entry_data, monkeypatch):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    flow.hass.states = MagicMock()
    flow.hass.states.async_all.return_value = []
    await flow.async_step_init()
    result = await flow.async_step_coordinates({CONF_LATITUDE: 91, CONF_LONGITUDE: 0})
    assert result["errors"] == {"base": "bad_coordinates"}
    result = await flow.async_step_zone()
    assert result["errors"] == {"base": "no_zones"}
    assert client.mock_calls == []


@pytest.mark.asyncio
async def test_existing_grid_404_uses_canonical_grid(entry_data, monkeypatch):
    flow = make_flow({**entry_data, CONF_FORECAST_LOCATION: COORDINATE_GRID}, {})
    client = mock_location_client(flow, monkeypatch, place_id="old-place")
    client.daily_forecasts.side_effect = [
        BoMApiError(404, "forecast"),
        client.daily_forecasts.return_value,
    ]
    await flow.async_step_init()
    result = await flow.async_step_existing()
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_FORECAST_LOCATION] == GRID
    assert flow.data[CONF_LATITUDE] == entry_data[CONF_LATITUDE]
    assert flow.data[CONF_LONGITUDE] == entry_data[CONF_LONGITUDE]


@pytest.mark.asyncio
async def test_new_place_does_not_inherit_old_station(entry_data, monkeypatch):
    flow = make_flow({**entry_data, CONF_OBSERVATION_STATION: "999"}, {})
    mock_location_client(flow, monkeypatch)
    await flow.async_step_init()
    await flow.async_step_place_search({CONF_PLACE_SEARCH: "Location"})
    result = await flow.async_step_place({CONF_PLACE_ID: "new-place"})
    assert result["step_id"] == "weather_name"
    assert flow.data[CONF_OBSERVATION_STATION] == "auto"
    assert "999" not in flow._station_choices()


@pytest.mark.asyncio
async def test_unknown_station_is_not_saved(entry_data, monkeypatch):
    flow = make_flow(entry_data, {})
    mock_location_client(flow, monkeypatch)
    await flow.async_step_init()
    await flow.async_step_coordinates({CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2})
    result = await flow.async_step_weather_name(
        {CONF_WEATHER_NAME: "Changed weather name", CONF_OBSERVATION_STATION: "999"}
    )
    assert result["step_id"] == "weather_name"
    assert result["errors"] == {CONF_OBSERVATION_STATION: "bad_station"}
    assert flow.data[CONF_OBSERVATION_STATION] == "auto"
    assert CONF_WEATHER_NAME not in flow.data
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults[CONF_WEATHER_NAME] == "Changed weather name"
    assert defaults[CONF_OBSERVATION_STATION] == "auto"


@pytest.mark.asyncio
async def test_all_stations_404_prevents_configuration(entry_data, monkeypatch):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    client.latest_observations_list.return_value = {"obs_list": []}
    client.latest_observations.side_effect = BoMApiError(404, "station")
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )
    assert result["step_id"] == "coordinates"
    assert result["errors"] == {"base": "bad_location"}
    assert flow.data == {}
    assert flow._config_entry.data == entry_data


@pytest.mark.asyncio
async def test_automatic_station_label_shows_nearest_availability(
    entry_data, monkeypatch
):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    client.latest_observations_list.return_value["obs_list"][0]["obs"]["temp"] = {}
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )
    assert result["step_id"] == "weather_name"
    choices = flow._station_choices()
    assert choices["auto"] == f"Automatic — {choices['123']}"
    assert "Nearest (123)" in choices["auto"]
    assert "no usable observations currently" in choices["auto"]
    assert flow.data[CONF_AUTOMATIC_STATION] == "auto"


def test_location_workflow_translation_consistency():
    root = ROOT / "custom_components" / "bureau_of_meteorology"
    source = json.loads((root / "strings.json").read_text())
    english = json.loads((root / "translations" / "en.json").read_text())
    for section in ("config", "options"):
        steps = ("place_search", "coordinates", "zone", "weather_name")
        if section == "options":
            steps += ("existing",)
        for step in steps:
            for field in ("title", "description"):
                assert (
                    source[section]["step"][step][field]
                    == (english[section]["step"][step][field])
                )
        for error in ("bad_station", "no_zones"):
            assert source[section]["error"][error] == english[section]["error"][error]


@pytest.mark.asyncio
@pytest.mark.parametrize("is_options", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
async def test_warning_enrichment_opt_in_saved(entry_data, is_options, enabled):
    """The checkbox is default-off on new and legacy entries."""
    entry_data.pop(CONF_WARNING_ENRICHMENT)
    options = make_flow(entry_data, {})
    flow = options if is_options else ConfigFlow()
    flow.hass = options.hass
    flow.location = options.location
    flow.data = {}
    result = await flow.async_step_sensors_create(
        {
            CONF_OBSERVATIONS_CREATE: False,
            CONF_FORECASTS_CREATE: False,
            CONF_WARNINGS_CREATE: True,
        }
    )
    assert result["step_id"] == "warnings_basename"
    schema = result["data_schema"]
    user_input = schema({CONF_WARNINGS_BASENAME: "Alerts"})
    assert user_input[CONF_WARNING_ENRICHMENT] is False
    assert CONF_WARNING_IMAGE_CACHE not in user_input
    user_input[CONF_WARNING_ENRICHMENT] = enabled
    result = await flow.async_step_warnings_basename(user_input)
    if enabled:
        assert result["step_id"] == "warning_images"
        cache_input = result["data_schema"]({})
        assert cache_input[CONF_WARNING_IMAGE_CACHE] is False
        result = await flow.async_step_warning_images(cache_input)
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is False
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WARNING_ENRICHMENT] is enabled
    assert result["data"][CONF_WARNINGS_BASENAME] == "Alerts"
    assert CONF_WARNING_ENRICHMENT not in entry_data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved", "override", "expected"),
    [
        (True, {}, True),
        (False, {CONF_WARNING_ENRICHMENT: True}, True),
        (True, {CONF_WARNING_ENRICHMENT: False}, False),
    ],
)
async def test_warning_enrichment_options_precedence(
    entry_data, saved, override, expected
):
    entry_data[CONF_WARNING_ENRICHMENT] = saved
    flow = make_flow(entry_data, override)
    result = await flow.async_step_warnings_basename()
    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults[CONF_WARNING_ENRICHMENT] is expected
    # Saving a new preference must not mutate the original entry data.
    result = await flow.async_step_warnings_basename(
        {CONF_WARNINGS_BASENAME: "Warnings", CONF_WARNING_ENRICHMENT: not expected}
    )
    if not expected:
        assert result["step_id"] == "warning_images"
        result = await flow.async_step_warning_images({CONF_WARNING_IMAGE_CACHE: True})
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is (not expected)
    assert result["data"][CONF_WARNING_ENRICHMENT] is not expected
    assert entry_data[CONF_WARNING_ENRICHMENT] is saved


@pytest.mark.asyncio
@pytest.mark.parametrize("is_options", [False, True])
async def test_no_warning_sensor_disables_enrichment(entry_data, is_options):
    entry_data[CONF_WARNING_ENRICHMENT] = True
    options = make_flow(entry_data, {})
    flow = options if is_options else ConfigFlow()
    flow.hass = options.hass
    flow.location = options.location
    flow.data = {
        CONF_WARNING_ENRICHMENT: True,
        CONF_WARNING_IMAGE_CACHE: True,
        CONF_SYNTHETIC_CAP_ALERTS_CREATE: True,
    }
    result = await flow.async_step_sensors_create(
        {
            CONF_OBSERVATIONS_CREATE: False,
            CONF_FORECASTS_CREATE: False,
            CONF_WARNINGS_CREATE: False,
        }
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WARNING_ENRICHMENT] is False
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is False
    assert result["data"][CONF_SYNTHETIC_CAP_ALERTS_CREATE] is False


def test_warning_enrichment_translations():
    root = ROOT / "custom_components" / "bureau_of_meteorology"
    source = json.loads((root / "strings.json").read_text())
    english = json.loads((root / "translations" / "en.json").read_text())
    for section in ("config", "options"):
        step = source[section]["step"]["warnings_basename"]
        translated = english[section]["step"]["warnings_basename"]
        assert (
            step["data"][CONF_WARNING_ENRICHMENT]
            == (translated["data"][CONF_WARNING_ENRICHMENT])
        )
        assert step["data"][CONF_WARNING_ENRICHMENT].startswith(
            "Enable Warning Enrichment (this will poll the BoM"
        )
        assert step["description"] == translated["description"]
        assert "additional BoM API requests" in step["description"]


@pytest.mark.asyncio
async def test_station_picker_offers_stations_dropped_by_bom_filter(
    entry_data, monkeypatch
):
    """Truganina, VIC: BoM's website filter drops the closest station (#434)."""
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    filtered = client.place_details.return_value
    unfiltered = deepcopy(filtered)
    unfiltered["place"]["location_hierarchy"] = {
        "nearest": {"id": "87031", "name": "Laverton", "distance": 300},
        "nearby": [
            {"id": "123", "name": "Nearest", "distance": 500},
            {"id": "87185", "name": "Point Cook", "distance": 1500},
        ],
    }

    async def place_details(place_id, *, filter=PLACE_AUTOCOMPLETE_FILTER, **_kw):
        return deepcopy(filtered if filter == PLACE_AUTOCOMPLETE_FILTER else unfiltered)

    client.place_details.side_effect = place_details
    client.latest_observations_list.return_value["obs_list"] += [
        {
            "stn": {"identity": {"bom_stn_num": station}},
            "obs": {
                "datetime_utc": "2026-12-10T00:00:00Z",
                "temp": {"dry_bulb_1min_cel": 20},
            },
        }
        for station in (87031, 87185)
    ]
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -37.8, CONF_LONGITUDE: 144.7}
    )

    assert result["step_id"] == "weather_name"
    # Automatic selection still mirrors BoM's website; the picker is nearest-first.
    assert list(flow._station_choices()) == ["auto", "87031", "123", "87185", "456"]
    assert flow.data[CONF_AUTOMATIC_STATION] == "auto"
    assert flow._station_choices()["auto"].startswith("Automatic — Nearest (123)")
    assert flow._station_choices()["87031"] == "Laverton (87031) — 0.3 km"

    await flow.async_step_weather_name(
        {CONF_WEATHER_NAME: "Home", CONF_OBSERVATION_STATION: "87031"}
    )
    assert flow.data[CONF_OBSERVATION_STATION] == "87031"
    assert flow._selected_station_name() == "Laverton"


@pytest.mark.asyncio
async def test_station_picker_keeps_filtered_stations_when_unfiltered_lookup_fails(
    entry_data, monkeypatch, caplog
):
    flow = make_flow(entry_data, {})
    client = mock_location_client(flow, monkeypatch)
    filtered = client.place_details.return_value

    async def place_details(place_id, *, filter=PLACE_AUTOCOMPLETE_FILTER, **_kw):
        if filter != PLACE_AUTOCOMPLETE_FILTER:
            raise BoMApiError(503, "unfiltered")
        return deepcopy(filtered)

    client.place_details.side_effect = place_details
    await flow.async_step_init()
    result = await flow.async_step_coordinates(
        {CONF_LATITUDE: -35.1, CONF_LONGITUDE: 139.2}
    )

    assert result["step_id"] == "weather_name"
    assert list(flow._station_choices()) == ["auto", "123", "456"]
    assert "unfiltered" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [None, False, True])
async def test_warning_image_cache_options_default(entry_data, override):
    entry_data[CONF_WARNING_IMAGE_CACHE] = True
    options = {} if override is None else {CONF_WARNING_IMAGE_CACHE: override}
    flow = make_flow(entry_data, options)
    result = await flow.async_step_warnings_basename(
        {CONF_WARNINGS_BASENAME: "Warnings", CONF_WARNING_ENRICHMENT: True}
    )
    assert result["step_id"] == "warning_images"
    assert result["data_schema"]({})[CONF_WARNING_IMAGE_CACHE] is (
        True if override is None else override
    )
    result = await flow.async_step_warning_images({CONF_WARNING_IMAGE_CACHE: True})
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is True
    result = await flow.async_step_warnings_basename(
        {CONF_WARNINGS_BASENAME: "Warnings", CONF_WARNING_ENRICHMENT: False}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("is_options", [False, True])
@pytest.mark.parametrize("enrichment", [False, True])
async def test_synthetic_cap_independent_of_enrichment(
    entry_data, is_options, enrichment
):
    entry_data.pop(CONF_SYNTHETIC_CAP_ALERTS_CREATE)
    options = make_flow(entry_data, {})
    flow = options if is_options else ConfigFlow()
    flow.hass = options.hass
    flow.location = options.location
    flow.data = {}
    result = await flow.async_step_sensors_create(
        {
            CONF_OBSERVATIONS_CREATE: False,
            CONF_FORECASTS_CREATE: False,
            CONF_WARNINGS_CREATE: True,
        }
    )
    assert result["step_id"] == "warnings_basename"
    values = result["data_schema"]({CONF_WARNINGS_BASENAME: "Home"})
    assert values[CONF_SYNTHETIC_CAP_ALERTS_CREATE] is False
    assert CONF_WARNING_IMAGE_CACHE not in values
    values[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = True
    values[CONF_WARNING_ENRICHMENT] = enrichment
    result = await flow.async_step_warnings_basename(values)
    if enrichment:
        assert result["step_id"] == "warning_images"
        result = await flow.async_step_warning_images({CONF_WARNING_IMAGE_CACHE: False})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SYNTHETIC_CAP_ALERTS_CREATE] is True
    assert result["data"][CONF_WARNING_ENRICHMENT] is enrichment
    assert result["data"][CONF_WARNING_IMAGE_CACHE] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [None, False, True])
async def test_synthetic_cap_options_precedence(entry_data, override):
    entry_data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = True
    options = {} if override is None else {CONF_SYNTHETIC_CAP_ALERTS_CREATE: override}
    flow = make_flow(entry_data, options)
    form = await flow.async_step_warnings_basename()
    values = form["data_schema"]({})
    assert values[CONF_SYNTHETIC_CAP_ALERTS_CREATE] is (override is not False)
    values[CONF_SYNTHETIC_CAP_ALERTS_CREATE] = False
    result = await flow.async_step_warnings_basename(values)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SYNTHETIC_CAP_ALERTS_CREATE] is False
    assert entry_data[CONF_SYNTHETIC_CAP_ALERTS_CREATE] is True


def test_synthetic_cap_translations():
    root = ROOT / "custom_components" / "bureau_of_meteorology"
    source = json.loads((root / "strings.json").read_text())
    english = json.loads((root / "translations/en.json").read_text())
    for section in ("config", "options"):
        step = source[section]["step"]["warnings_basename"]
        translated = english[section]["step"]["warnings_basename"]
        assert (
            step["data"][CONF_SYNTHETIC_CAP_ALERTS_CREATE]
            == (translated["data"][CONF_SYNTHETIC_CAP_ALERTS_CREATE])
        )
        assert step["description"] == translated["description"]
