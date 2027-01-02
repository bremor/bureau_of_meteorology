"""Config entry setup must be retried when BOM cannot be reached."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology.const import (
    COLLECTOR,
    CONF_AUTOMATIC_STATION,
    CONF_FORECAST_LOCATION,
    CONF_OBSERVATION_STATION,
    CONF_PLACE_ID,
    CONF_PLACE_NAME,
    CONF_SYNTHETIC_CAP_ALERTS_CREATE,
    CONF_WARNING_ENRICHMENT,
    CONF_WARNING_IMAGE_CACHE,
    CONF_WARNINGS_CREATE,
    COORDINATOR,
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
    def __init__(self, hass, collector, config_entry=None):
        self.hass = hass
        self.collector = collector
        self.config_entry = config_entry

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
async def test_integration_setup_publishes_global_notices_once(setup_env, monkeypatch):
    from custom_components.bureau_of_meteorology import user_notices

    hass, _ = setup_env
    monkeypatch.setattr(
        user_notices,
        "GLOBAL_NOTICES",
        {"future_change": user_notices.ir.IssueSeverity.WARNING},
    )
    create_issue = MagicMock()
    monkeypatch.setattr(user_notices.ir, "async_create_issue", create_issue)
    assert await integration.async_setup(hass, {}) is True
    create_issue.assert_called_once_with(
        hass,
        DOMAIN,
        "global_future_change",
        is_fixable=False,
        severity=user_notices.ir.IssueSeverity.WARNING,
        translation_key="future_change",
        translation_placeholders=None,
    )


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
async def test_migrate_entry_from_v1_preserves_data_and_maps_weather_name(setup_env):
    hass, entry = setup_env
    entry.version = 1
    entry.data["forecasts_basename"] = "Home"
    entry.data["observations_basename"] = "Station"
    entry.data["forecasts_monitored"] = ["temp_max"]
    original_data = entry.data.copy()

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 3
    assert entry.data == {**original_data, "weather_name": "Home"}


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

    hass.config_entries.async_update_entry = create_autospec(
        modern_update_entry, side_effect=modern_update_entry
    )

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 3
    assert entry.data["weather_name"] == "Home"
    assert entry.data["observations_basename"] == "Station"
    assert hass.config_entries.async_update_entry.call_count == 2


@pytest.mark.asyncio
async def test_migrate_entry_propagates_modern_update_type_error(setup_env):
    hass, _ = setup_env
    entry = ModernConfigEntry(version=2, data={})

    def modern_update_entry(entry, *, data=None, version=None):
        raise TypeError("unexpected migration error")

    hass.config_entries.async_update_entry = create_autospec(
        modern_update_entry, side_effect=modern_update_entry
    )

    with pytest.raises(TypeError, match="unexpected migration error"):
        await integration.async_migrate_entry(hass, entry)

    assert entry.version == 2
    hass.config_entries.async_update_entry.assert_called_once()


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
@pytest.mark.parametrize("use_saved_location_options", [False, True])
async def test_setup_uses_saved_location_as_a_complete_selection(
    setup_env, monkeypatch, use_saved_location_options
):
    hass, entry = setup_env
    original_data = entry.data.copy()
    entry.options = {"weather_name": "Updated weather name"}
    expected = ("melbourne", -37.81, 144.96)
    if use_saved_location_options:
        entry.options.update(
            {
                CONF_PLACE_ID: "adelaide",
                CONF_PLACE_NAME: "Adelaide",
                CONF_LATITUDE: -34.9,
                CONF_LONGITUDE: 138.6,
            }
        )
        expected = ("adelaide", -34.9, 138.6)
    original_options = entry.options.copy()
    search = AsyncMock()
    monkeypatch.setattr(integration, "search_places", search)

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)

    assert await integration.async_setup_entry(hass, entry) is True

    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert (collector.place_id, collector.latitude, collector.longitude) == expected
    search.assert_not_awaited()
    hass.config_entries.async_update_entry.assert_not_called()
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()
    assert entry.data == original_data
    assert entry.options == original_options


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source", ["data", "options", "legacy_options", "partial_options"]
)
async def test_setup_uses_preferences_from_selected_location_only(
    setup_env, monkeypatch, source
):
    hass, entry = setup_env
    forecast = {
        "gridcells": {"forecast": {"x": 100, "y": 200}},
        "timezone": "Australia/Melbourne",
    }
    entry.data.update(
        {
            CONF_OBSERVATION_STATION: "12345",
            CONF_AUTOMATIC_STATION: "12346",
            CONF_FORECAST_LOCATION: forecast,
        }
    )
    expected = ("12345", "12346", forecast)
    if source in ("options", "legacy_options"):
        entry.options = {
            CONF_PLACE_ID: "adelaide",
            CONF_LATITUDE: -34.9,
            CONF_LONGITUDE: 138.6,
        }
        expected = ("auto", "auto", None)
        if source == "options":
            new_forecast = {
                "gridcells": {"forecast": {"x": 101, "y": 201}},
                "timezone": "Australia/Adelaide",
            }
            entry.options.update(
                {
                    CONF_OBSERVATION_STATION: "auto",
                    CONF_AUTOMATIC_STATION: "23456",
                    CONF_FORECAST_LOCATION: new_forecast,
                }
            )
            expected = ("auto", "23456", new_forecast)
    elif source == "partial_options":
        entry.options = {CONF_OBSERVATION_STATION: "34567"}
    original_data = entry.data.copy()
    original_options = entry.options.copy()

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)

    assert await integration.async_setup_entry(hass, entry) is True

    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert (
        collector.station_id,
        collector.automatic_station_id,
        collector.forecast_location,
    ) == expected
    hass.config_entries.async_update_entry.assert_not_called()
    assert entry.data == original_data
    assert entry.options == original_options


@pytest.mark.asyncio
@pytest.mark.parametrize("forecast", [{}, {"timezone": "Australia/Melbourne"}])
async def test_setup_rejects_malformed_saved_forecast_location(setup_env, forecast):
    hass, entry = setup_env
    entry.data[CONF_FORECAST_LOCATION] = forecast

    with pytest.raises(
        ConfigEntryNotReady, match="Invalid saved BoM forecast location"
    ):
        await integration.async_setup_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_not_called()
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()
    assert entry.entry_id not in hass.data.get(DOMAIN, {})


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
        SimpleNamespace(entity_id="weather.custom", unique_id="Home", platform=DOMAIN),
        SimpleNamespace(
            entity_id="weather.custom_hourly",
            unique_id="Home_hourly",
            platform=DOMAIN,
        ),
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
async def test_unload_preserves_user_disabled_deselected_entity(setup_env, monkeypatch):
    hass, entry = setup_env
    entry.data.update(
        {
            "observations_create": True,
            "observations_basename": "Station",
            "observations_monitored": ["temp"],
        }
    )
    entry.options = {"observations_monitored": ["humidity"]}
    listener = MagicMock()
    hass.data[DOMAIN] = {entry.entry_id: {UPDATE_LISTENER: listener}}
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    registry = SimpleNamespace(async_remove=MagicMock())
    entities = [
        SimpleNamespace(
            entity_id="sensor.user_disabled",
            unique_id="Station_temp",
            disabled_by=integration.er.RegistryEntryDisabler.USER,
        ),
        SimpleNamespace(
            entity_id="sensor.no_longer_configured",
            unique_id="Station_pressure",
        ),
    ]
    monkeypatch.setattr(integration.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _registry, _id: entities,
    )

    assert await integration.async_unload_entry(hass, entry) is True

    registry.async_remove.assert_called_once_with(
        entity_id="sensor.no_longer_configured"
    )
    listener.assert_called_once()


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
    ("data", "options", "expected"),
    [
        ({}, {}, False),
        ({CONF_WARNINGS_CREATE: True}, {}, False),
        ({CONF_WARNING_ENRICHMENT: True}, {}, False),
        ({CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: True}, {}, True),
        ({CONF_WARNINGS_CREATE: False, CONF_WARNING_ENRICHMENT: True}, {}, False),
        ({CONF_WARNINGS_CREATE: True}, {CONF_WARNING_ENRICHMENT: True}, True),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: True},
            {CONF_WARNING_ENRICHMENT: False},
            False,
        ),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: True},
            {CONF_WARNINGS_CREATE: False},
            False,
        ),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: False},
            {CONF_WARNING_ENRICHMENT: True},
            True,
        ),
        (
            {CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: True},
            {CONF_PLACE_ID: "adelaide", CONF_LATITUDE: -34.9, CONF_LONGITUDE: 138.6},
            True,
        ),
        ({CONF_WARNINGS_CREATE: True, CONF_WARNING_ENRICHMENT: "true"}, {}, False),
    ],
)
async def test_setup_warning_enrichment_opt_in(
    setup_env, monkeypatch, data, options, expected
):
    hass, entry = setup_env
    entry.data.update(data)
    entry.options = options.copy()
    original_data = entry.data.copy()

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Melbourne"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry) is True
    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert (collector._warning_enrichment is not None) is expected
    assert entry.data == original_data
    assert entry.options == options
    hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_warning_enrichment_option_change_reloads_entry(setup_env):
    hass, entry = setup_env
    hass.config_entries.async_reload = AsyncMock()
    await integration.async_update_options(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.asyncio
async def test_image_cache_enabled_setup_uses_client_download_callback(
    setup_env, monkeypatch, tmp_path
):
    """Opting into storage must not fail on the client transport interface."""
    hass, entry = setup_env
    hass.config = SimpleNamespace(media_dirs={"local": tmp_path})
    entry.options = {
        CONF_WARNINGS_CREATE: True,
        CONF_WARNING_ENRICHMENT: True,
        CONF_WARNING_IMAGE_CACHE: True,
    }

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Adelaide"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry) is True
    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    cache = collector._warning_enrichment._image_cache
    assert cache is not None
    assert cache.fetch.__self__ is collector.client
    assert cache.fetch.__func__ is type(collector.client).warning_image
    assert cache.root.is_relative_to(tmp_path)


@pytest.mark.asyncio
async def test_image_cache_without_media_directory_still_sets_up(
    setup_env, monkeypatch
):
    """Missing optional media storage must not prevent base warnings loading."""
    hass, entry = setup_env
    entry.options = {
        CONF_WARNINGS_CREATE: True,
        CONF_WARNING_ENRICHMENT: True,
        CONF_WARNING_IMAGE_CACHE: True,
    }

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Adelaide"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry) is True
    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert collector._warning_enrichment._image_cache is None


@pytest.mark.asyncio
async def test_unload_preserves_enabled_cache_and_cleans_when_disabled(
    setup_env, monkeypatch, tmp_path
):
    """Ordinary reloads retain images; disabling caching removes only this entry."""
    from custom_components.bureau_of_meteorology.PyBoM.warning_images import (
        WarningImageCache,
    )

    hass, entry = setup_env
    hass.config = SimpleNamespace(media_dirs={"local": str(tmp_path)})
    entry.data.update(
        {
            CONF_WARNINGS_CREATE: True,
            CONF_WARNING_ENRICHMENT: True,
            CONF_WARNING_IMAGE_CACHE: True,
        }
    )
    cache = WarningImageCache(tmp_path, "local", entry.entry_id, None)
    cache._store(b"\x89PNG\r\n\x1a\nexample")
    other = WarningImageCache(tmp_path, "local", "different-entry", None)
    other._store(b"\x89PNG\r\n\x1a\nother")
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    monkeypatch.setattr(
        integration.er,
        "async_get",
        lambda _hass: SimpleNamespace(async_remove=MagicMock()),
    )
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _registry, _id: [],
    )

    def prepare_unload():
        hass.data[DOMAIN] = {entry.entry_id: {UPDATE_LISTENER: MagicMock()}}

    prepare_unload()
    assert await integration.async_unload_entry(hass, entry) is True
    assert cache.root.is_dir()

    entry.options[CONF_WARNING_IMAGE_CACHE] = False
    prepare_unload()
    assert await integration.async_unload_entry(hass, entry) is True
    assert not cache.root.exists()
    assert other.root.exists()


@pytest.mark.asyncio
async def test_remove_entry_cleans_cache_even_when_enabled(
    setup_env, tmp_path, monkeypatch
):
    from custom_components.bureau_of_meteorology.PyBoM.warning_images import (
        WarningImageCache,
    )

    hass, entry = setup_env
    hass.config = SimpleNamespace(media_dirs={"local": str(tmp_path)})
    cache = WarningImageCache(tmp_path, "local", entry.entry_id, None)
    cache._store(b"\x89PNG\r\n\x1a\nexample")
    from custom_components.bureau_of_meteorology import user_notices

    delete_issue = MagicMock()
    monkeypatch.setattr(user_notices.ir, "async_delete_issue", delete_issue)

    await integration.async_remove_entry(hass, entry)
    assert not cache.root.exists()
    delete_issue.assert_called_once_with(
        hass, DOMAIN, f"hourly_weather_deprecated_{entry.entry_id}"
    )


@pytest.mark.asyncio
async def test_setup_with_cache_disabled_removes_previous_images(
    setup_env, monkeypatch, tmp_path
):
    """Disabled caching cleans up files even if there is no prior unload."""
    from custom_components.bureau_of_meteorology.PyBoM.warning_images import (
        WarningImageCache,
    )

    hass, entry = setup_env
    hass.config = SimpleNamespace(media_dirs={"local": str(tmp_path)})
    entry.options = {
        CONF_WARNINGS_CREATE: True,
        CONF_WARNING_ENRICHMENT: True,
        CONF_WARNING_IMAGE_CACHE: False,
    }
    cache = WarningImageCache(tmp_path, "local", entry.entry_id, None)
    cache._store(b"\x89PNG\r\n\x1a\nexample")

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Adelaide"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry) is True
    assert not cache.root.exists()
    collector = hass.data[DOMAIN][entry.entry_id][COLLECTOR]
    assert collector._warning_enrichment._image_cache is None


@pytest.mark.asyncio
async def test_synthetic_cap_setup_without_enrichment(setup_env, monkeypatch):
    hass, entry = setup_env
    entry.options = {
        CONF_WARNINGS_CREATE: True,
        CONF_SYNTHETIC_CAP_ALERTS_CREATE: True,
        CONF_WARNING_ENRICHMENT: False,
        CONF_WARNING_IMAGE_CACHE: False,
    }

    async def fake_update(self):
        self.locations_data = {"data": {"timezone": "Australia/Adelaide"}}

    monkeypatch.setattr(collector_module.NewApiCollector, "async_update", fake_update)
    assert await integration.async_setup_entry(hass, entry)
    data = hass.data[DOMAIN][entry.entry_id]
    assert data[COORDINATOR].synthetic_cap_enabled is True
    assert data[COLLECTOR]._warning_enrichment is None
