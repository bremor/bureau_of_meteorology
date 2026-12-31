"""Regression tests for combined weather entities and staged migration."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.components.weather import WeatherEntityFeature

from custom_components import bureau_of_meteorology as integration
from custom_components.bureau_of_meteorology import (
    user_notices,
    weather,
    weather_deprecation,
)
from custom_components.bureau_of_meteorology.const import DOMAIN


def _registered(entry_id, unique_id, entity_id, *, platform=DOMAIN, disabled_by=None):
    return SimpleNamespace(
        config_entry_id=entry_id,
        unique_id=unique_id,
        entity_id=entity_id,
        platform=platform,
        disabled_by=disabled_by,
    )


@pytest.fixture
def env(monkeypatch):
    entries = []
    issues = {}
    registry = SimpleNamespace(async_remove=MagicMock())
    monkeypatch.setattr(weather_deprecation.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        weather_deprecation.er,
        "async_entries_for_config_entry",
        lambda _registry, entry_id: [
            row for row in entries if row.config_entry_id == entry_id
        ],
    )

    def create(_hass, domain, issue_id, **kwargs):
        issues[domain, issue_id] = kwargs

    def delete(_hass, domain, issue_id):
        issues.pop((domain, issue_id), None)

    create_issue = MagicMock(side_effect=create)
    monkeypatch.setattr(user_notices.ir, "async_create_issue", create_issue)
    monkeypatch.setattr(user_notices.ir, "async_delete_issue", delete)
    listeners = []

    def listen(event_type, listener):
        assert event_type == weather_deprecation.er.EVENT_ENTITY_REGISTRY_UPDATED
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    hass = SimpleNamespace(data={DOMAIN: {}}, bus=SimpleNamespace(async_listen=listen))

    def config(entry_id, name, **options):
        collector = SimpleNamespace(
            last_update_success=True,
            locations_data={"data": {"timezone": "Australia/Perth"}},
            observations_data={"data": {}},
            daily_forecasts_data={
                "data": [
                    {
                        "date": "2026-12-16T00:00:00Z",
                        "temp_max": 32,
                        "temp_min": 21,
                        "icon_descriptor": "sunny",
                        "rain_amount_max": 0,
                        "rain_chance": 0,
                    }
                ]
            },
            hourly_forecasts_data={
                "data": [
                    {
                        "time": "2026-12-16T01:00:00Z",
                        "temp": 25,
                        "icon_descriptor": "sunny",
                        "rain_amount_max": 0,
                        "rain_chance": 0,
                        "wind_direction": 90,
                        "wind_speed_kilometre": 10,
                        "wind_gust_speed_kilometre": 15,
                        "relative_humidity": 50,
                        "uv": 3,
                        "is_night": False,
                    }
                ]
            },
        )
        hass.data[DOMAIN][entry_id] = {
            "collector": collector,
            "coordinator": SimpleNamespace(last_update_success=True),
        }
        unload = []
        return SimpleNamespace(
            entry_id=entry_id,
            data={"weather_name": name},
            options=options,
            async_on_unload=unload.append,
            unload=unload,
        )

    async def setup(entry):
        add = MagicMock()
        await weather.async_setup_entry(hass, entry, add)
        add.assert_called_once()
        assert add.call_args.kwargs == {"update_before_add": False}
        return add.call_args.args[0]

    def fire(entity_id):
        for listener in listeners:
            listener(SimpleNamespace(data={"entity_id": entity_id}))

    return SimpleNamespace(
        entries=entries,
        issues=issues,
        create_issue=create_issue,
        registry=registry,
        hass=hass,
        config=config,
        setup=setup,
        listeners=listeners,
        fire=fire,
    )


def _notice(env, entry):
    return env.issues[DOMAIN, f"hourly_weather_deprecated_{entry.entry_id}"]


@pytest.mark.asyncio
async def test_new_location_combined_weather_has_both_forecasts(env):
    entry = env.config("new", "Perth")
    (combined,) = await env.setup(entry)
    assert combined.unique_id == combined.name == "Perth"
    assert combined.supported_features == (
        WeatherEntityFeature.FORECAST_DAILY | WeatherEntityFeature.FORECAST_HOURLY
    )
    assert (await combined.async_forecast_daily())[0]["native_temperature"] == 32
    assert (await combined.async_forecast_hourly())[0]["native_temperature"] == 25
    assert combined.should_poll is False
    assert not env.issues
    assert not env.listeners


@pytest.mark.asyncio
@pytest.mark.parametrize("disabled_by", [None, "user", "integration"])
async def test_upgrade_preserves_registered_hourly_and_custom_ids(env, disabled_by):
    entry = env.config("existing", "Perth")
    env.entries.extend(
        [
            _registered("existing", "Perth", "weather.custom_daily"),
            _registered(
                "existing",
                "Perth_hourly",
                "weather.custom_hourly",
                disabled_by=disabled_by,
            ),
        ]
    )
    combined, hourly = await env.setup(entry)
    assert [combined.unique_id, hourly.unique_id] == ["Perth", "Perth_hourly"]
    assert combined.collector is hourly.collector
    assert combined.coordinator is hourly.coordinator
    assert combined._attr_device_info == hourly._attr_device_info
    assert hourly.supported_features == WeatherEntityFeature.FORECAST_HOURLY
    assert (
        await combined.async_forecast_hourly() == await hourly.async_forecast_hourly()
    )
    # Both entities must preserve unknown day/night data from the shared mapper.
    combined.collector.hourly_forecasts_data["data"][0]["is_night"] = None
    assert (await combined.async_forecast_hourly())[0]["is_daytime"] is None
    assert (await hourly.async_forecast_hourly())[0]["is_daytime"] is None
    with pytest.raises(NotImplementedError):
        await hourly.async_forecast_daily()
    notice = _notice(env, entry)
    assert notice["is_fixable"] is False
    assert notice["severity"] == user_notices.ir.IssueSeverity.WARNING
    assert notice["translation_key"] == "hourly_weather_deprecated"
    assert notice["translation_placeholders"] == {
        "hourly_entity_id": "weather.custom_hourly",
        "replacement_entity_id": "weather.custom_daily",
    }
    env.registry.async_remove.assert_not_called()


@pytest.mark.asyncio
async def test_multiple_entries_and_options_are_scoped(env):
    first = env.config("first", "Old name", weather_name="Perth")
    second = env.config("second", "Darwin")
    third = env.config("third", "Sydney")
    env.entries.extend(
        [
            _registered("first", "Perth", "weather.west"),
            _registered("first", "Perth_hourly", "weather.west_hourly"),
            _registered("second", "Darwin", "weather.north"),
            _registered("second", "Darwin_hourly", "weather.north_hourly"),
            _registered("first", "Sydney_hourly", "weather.unrelated"),
            _registered("third", "Sydney_hourly", "sensor.other"),
            _registered("third", "Sydney_hourly", "weather.other", platform="other"),
        ]
    )
    assert len(await env.setup(first)) == 2
    assert len(await env.setup(second)) == 2
    assert len(await env.setup(third)) == 1
    assert len(env.issues) == 2
    assert (
        _notice(env, first)["translation_placeholders"]["replacement_entity_id"]
        == "weather.west"
    )
    assert (
        _notice(env, second)["translation_placeholders"]["replacement_entity_id"]
        == "weather.north"
    )
    await integration.async_remove_entry(env.hass, first)
    assert (DOMAIN, "hourly_weather_deprecated_first") not in env.issues
    assert len(env.issues) == 1


@pytest.mark.asyncio
async def test_missing_replacement_uses_actual_registered_id_when_created(env):
    entry = env.config("existing", "Perth")
    env.entries.append(_registered("existing", "Perth_hourly", "weather.old"))
    assert len(await env.setup(entry)) == 2
    assert not env.issues
    env.entries.append(_registered("existing", "Perth", "weather.perth_2"))
    env.fire("weather.perth_2")
    assert (
        _notice(env, entry)["translation_placeholders"]["replacement_entity_id"]
        == "weather.perth_2"
    )


@pytest.mark.asyncio
async def test_rename_remove_reload_and_listener_cleanup(env):
    entry = env.config("existing", "Perth")
    daily = _registered("existing", "Perth", "weather.perth")
    hourly = _registered("existing", "Perth_hourly", "weather.perth_hourly")
    env.entries.extend([daily, hourly])
    assert len(await env.setup(entry)) == 2
    env.fire("sensor.unrelated")
    env.fire("weather.unrelated")
    assert env.create_issue.call_count == 1
    daily.entity_id = "weather.new_daily"
    env.fire(daily.entity_id)
    hourly.entity_id = "weather.new_hourly"
    env.fire(hourly.entity_id)
    assert _notice(env, entry)["translation_placeholders"] == {
        "hourly_entity_id": "weather.new_hourly",
        "replacement_entity_id": "weather.new_daily",
    }
    for unsubscribe in entry.unload:
        unsubscribe()
    assert not env.listeners
    entry.unload.clear()
    assert len(await env.setup(entry)) == 2
    assert len(env.listeners) == 1
    env.entries.remove(hourly)
    env.fire(hourly.entity_id)
    assert not env.issues
    for unsubscribe in entry.unload:
        unsubscribe()
    entry.unload.clear()
    assert len(await env.setup(entry)) == 1
    assert not env.listeners
    assert not env.issues


@pytest.mark.asyncio
async def test_new_location_clears_stale_notice(env):
    entry = env.config("existing", "Perth")
    env.issues[DOMAIN, "hourly_weather_deprecated_existing"] = {}
    assert len(await env.setup(entry)) == 1
    assert not env.issues
