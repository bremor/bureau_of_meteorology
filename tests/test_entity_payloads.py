"""Tests for entity behavior consuming the new API collector's mapped payloads."""

import asyncio
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.const import (
    ATTR_ATTRIBUTION,
    ATTR_DATE,
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.util import slugify
from homeassistant.util.unit_system import METRIC_SYSTEM

from custom_components.bureau_of_meteorology import BomDataUpdateCoordinator
from custom_components.bureau_of_meteorology import weather as weather_platform
from custom_components.bureau_of_meteorology.conditions import resolve_condition
from custom_components.bureau_of_meteorology.const import (
    ATTRIBUTION,
    FORECAST_SENSOR_TYPES,
    OBSERVATION_SENSOR_TYPES,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.PyBoM.api_client import NewApiPayloadMapper
from custom_components.bureau_of_meteorology.PyBoM.new_collector import NewApiCollector
from custom_components.bureau_of_meteorology.PyBoM.payload_validation import valid_date
from custom_components.bureau_of_meteorology.sensor import (
    ForecastSensor,
    NowLaterSensor,
    ObservationSensor,
    SensorBase,
    WarningsSensor,
    calculate_dew_point,
)
from custom_components.bureau_of_meteorology.weather import WeatherDaily, WeatherHourly


def _collector(**overrides):
    fields = {
        "last_update_success": True,
        "warnings_update_success": True,
        "locations_data": {"data": {"timezone": "Australia/Darwin"}},
        "observations_data": {"metadata": {}, "data": {}},
        "daily_forecasts_data": {"metadata": {}, "data": []},
        "hourly_forecasts_data": {"metadata": {}, "data": []},
        "warnings_data": {"metadata": {}, "data": []},
        "_cache": {},
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _hass_data(collector, data=None, add_listener=None):
    coordinator = SimpleNamespace(
        data=data or {},
        last_update_success=True,
        async_add_listener=add_listener or (lambda *_args, **_kwargs: None),
    )
    return {"collector": collector, "coordinator": coordinator}


class _FakeTimer:
    def cancel(self):
        pass


def _coordinator_hass():
    return SimpleNamespace(
        loop=asyncio.get_running_loop(),
        bus=SimpleNamespace(async_listen=lambda *_args, **_kwargs: lambda: None),
        states=SimpleNamespace(async_remove=lambda *_args, **_kwargs: None),
        is_stopping=False,
        async_run_hass_job=lambda job, *args, **kwargs: job.target(*args),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("entity_class", [WeatherDaily, WeatherHourly])
async def test_weather_manual_update_refreshes_coordinator(entity_class):
    collector = _collector()
    coordinator = SimpleNamespace(
        data={},
        last_update_success=True,
        async_add_listener=lambda *_args, **_kwargs: None,
        async_refresh=AsyncMock(),
    )
    weather = entity_class(
        {"collector": collector, "coordinator": coordinator},
        "Home",
    )

    await weather.async_update()

    coordinator.async_refresh.assert_awaited_once_with()


@pytest.mark.parametrize(
    ("temperature", "humidity", "expected"),
    [(25, 50, 13.8), (30, 80, 26.2), (20, 60, 12.0)],
)
def test_calculate_dew_point_matches_tetens_formula(temperature, humidity, expected):
    assert calculate_dew_point(temperature, humidity) == expected


@pytest.mark.parametrize("read_only", [False, True])
def test_sensor_coordinator_callback_ignores_response_timestamp_only_changes(
    read_only,
):
    class TimestampSensor(SensorBase):
        timestamp = "2026-01-20T12:02:18+11:00"
        issue_time = "2026-01-20T11:00:12+11:00"
        writes = 0

        @property
        def available(self):
            return True

        @property
        def state(self):
            return "mdi:weather-sunny"

        @property
        def extra_state_attributes(self):
            attributes = {
                "response_timestamp": self.timestamp,
                "issue_time": self.issue_time,
            }
            return MappingProxyType(attributes) if read_only else attributes

        def async_write_ha_state(self):
            self.writes += 1

    sensor = object.__new__(TimestampSensor)
    sensor._last_state_signature = None

    sensor._update_callback()
    assert sensor.writes == 1

    sensor.timestamp = "2026-01-20T12:11:55+11:00"
    sensor._update_callback()
    assert sensor.writes == 1

    sensor.issue_time = "2026-01-20T12:00:12+11:00"
    sensor._update_callback()
    assert sensor.writes == 2


@pytest.fixture(params=[WeatherDaily, WeatherHourly])
def weather_callback_context(request, monkeypatch):
    clock = SimpleNamespace(now=datetime(2026, 10, 22, 15, 30, tzinfo=UTC))
    collector = _collector(
        observations_data={
            "metadata": {},
            "data": {
                "temp": 23,
                "humidity": 70,
                "wind_speed_kilometre": 10,
                "wind_direction": "N",
            },
        },
        hourly_forecasts_data={
            "data": [{"time": "2026-10-22T15:00:00+00:00", "icon_descriptor": "rain"}]
        },
        _cache={
            key: {"timestamp": clock.now.timestamp()}
            for key in ("daily_forecasts", "hourly_forecasts")
        },
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now.astimezone(tz) if tz else clock.now.replace(tzinfo=None)

    monkeypatch.setattr(weather_platform, "datetime", FrozenDateTime)
    weather = request.param(_hass_data(collector), "Home")
    weather.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    monkeypatch.setattr(weather, "async_write_ha_state", Mock())
    return weather, collector, clock


@pytest.mark.asyncio
async def test_weather_refreshes_forecast_subscriptions(weather_callback_context):
    weather, collector, _ = weather_callback_context
    listeners = []

    def add_listener(listener):
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    weather.coordinator.async_add_listener = add_listener
    weather.hass.loop = asyncio.get_running_loop()
    weather.hass.async_create_task = asyncio.create_task
    weather.hass.states = Mock()
    weather.entity_id = "weather.home"

    if isinstance(weather, WeatherDaily):
        forecast_type, field = "daily", "temp_max"
        future = {
            "date": "2026-10-24T00:00:00Z",
            "temp_max": 30,
            "temp_min": 18,
            "icon_descriptor": "sunny",
            "rain_amount_max": 0,
            "rain_chance": 0,
        }
        collector.daily_forecasts_data["data"].append(future)
    else:
        forecast_type, field = "hourly", "temp"
        current = collector.hourly_forecasts_data["data"][0]
        current.update(
            temp=23,
            rain_amount_max=2,
            rain_chance=30,
            wind_direction=150,
            wind_speed_kilometre=18,
            wind_gust_speed_kilometre=28,
            relative_humidity=55,
            uv=4,
            is_night=True,
        )
        future = {**current, "time": "2026-10-22T16:00:00Z", "temp": 30}
        collector.hourly_forecasts_data["data"].append(future)

    await weather.async_added_to_hass()
    (refresh,) = listeners
    messages = []
    # Home Assistant's websocket handler subscribes and requests the first forecast.
    unsubscribe = weather.async_subscribe_forecast(forecast_type, messages.append)
    await weather.async_update_listeners({forecast_type})
    assert messages[-1][-1]["temperature"] == 30

    future[field] = 35
    refresh()
    await asyncio.sleep(0)
    assert [message[-1]["temperature"] for message in messages] == [30, 35]
    weather.async_write_ha_state.assert_called_once()

    for source in (collector, weather.coordinator):
        # A failed refresh must also invalidate any delivery still in the queue.
        refresh()
        source.last_update_success = False
        refresh()
        await asyncio.sleep(0)
        assert len(messages) == 2
        source.last_update_success = True

    future[field] = 32
    refresh()
    await asyncio.sleep(0)
    assert [message[-1]["temperature"] for message in messages] == [30, 35, 32]

    refresh()
    unsubscribe()
    await asyncio.sleep(0)
    refresh()
    await asyncio.sleep(0)
    assert len(messages) == 3

    unsubscribe = weather.async_subscribe_forecast(forecast_type, messages.append)
    refresh()
    await weather.async_remove(force_remove=True)
    await asyncio.sleep(0)
    assert not listeners
    assert len(messages) == 3
    unsubscribe()


def test_weather_callback_writes_changed_standard_attributes(weather_callback_context):
    weather, collector, _ = weather_callback_context
    weather._update_callback()
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 1

    collector.observations_data["data"]["temp"] = 25
    assert weather.state == "rainy"
    assert weather.state_attributes["temperature"] == 25
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 2

    collector.observations_data["data"]["humidity"] = 80
    assert weather.state_attributes["humidity"] == 80
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 3

    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 3


def test_weather_callback_tracks_condition_icon_freshness_and_availability(
    weather_callback_context,
):
    weather, collector, clock = weather_callback_context
    weather._update_callback()
    assert weather.state == "rainy"
    assert weather.icon == "mdi:weather-pouring"
    assert weather.extra_state_attributes["condition_source"] == "hourly"
    assert weather.async_write_ha_state.call_count == 1

    collector.hourly_forecasts_data["data"][0]["icon_descriptor"] = "shower"
    assert weather.state == "rainy"
    assert weather.icon == "mdi:weather-rainy"
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 2

    collector.hourly_forecasts_data["data"][0]["icon_descriptor"] = "cloudy"
    assert weather.state == "cloudy"
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 3

    clock.now = clock.now.replace(minute=46)
    assert weather.state is None
    assert weather.extra_state_attributes["condition_source"] == "unavailable"
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 4
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 4

    for source, unavailable_count in ((collector, 5), (weather.coordinator, 7)):
        source.last_update_success = False
        weather._update_callback()
        assert weather.async_write_ha_state.call_count == unavailable_count
        source.last_update_success = True
        weather._update_callback()
        assert weather.async_write_ha_state.call_count == unavailable_count + 1
    assert weather.async_write_ha_state.call_count == 8


def test_weather_callback_handles_missing_observations_when_unavailable(
    weather_callback_context,
):
    weather, collector, _ = weather_callback_context
    weather._update_callback()
    observations = collector.observations_data
    collector.last_update_success = False
    collector.observations_data = None
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 2

    collector.observations_data = observations
    collector.last_update_success = True
    weather._update_callback()
    assert weather.async_write_ha_state.call_count == 3


@pytest.mark.parametrize("entity_class", [WeatherDaily, WeatherHourly])
def test_native_weather_observations_follow_current_station_snapshot(entity_class):
    mapped = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {
                    "dry_bulb_1min_cel": 23.6,
                    "apparent_1min_cel": 25.25,
                    "dew_pnt_1min_cel": 17.5,
                    "rel_hum_percent": 80,
                },
                "pres": {"msl_hpa": 1013.25},
                "visibility": {"horiz_m": 750},
                "wind": {"gust_speed_10m_mps": 5, "gust_speed_10m_max_mps": 10},
            }
        },
    )
    NewApiCollector._flatten_observations(mapped["data"])
    collector = _collector(observations_data=mapped)
    weather = entity_class(_hass_data(collector), "Darwin")
    assert weather.native_temperature == 23.6
    assert weather.humidity == 80
    assert weather.native_apparent_temperature == 25.3
    assert weather.native_dew_point == 17.5
    assert weather.native_pressure == 1013.25
    assert weather.native_visibility == 0.75
    assert weather.native_wind_gust_speed == 18
    assert weather.native_temperature_unit == UnitOfTemperature.CELSIUS
    assert weather.native_pressure_unit == UnitOfPressure.HPA
    assert weather.native_visibility_unit == UnitOfLength.KILOMETERS
    assert weather.native_wind_speed_unit == UnitOfSpeed.KILOMETERS_PER_HOUR
    assert weather.available

    # A later station snapshot without optional observations must not retain
    # any values from the previous station or substitute forecast/max gust.
    mapped = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {"dry_bulb_1min_cel": 24},
                "wind": {"gust_speed_10m_max_mps": 10},
            }
        },
    )
    NewApiCollector._flatten_observations(mapped["data"])
    collector.observations_data = mapped
    assert weather.native_temperature == 24
    assert weather.native_apparent_temperature is None
    assert weather.native_dew_point is None
    assert weather.native_pressure is None
    assert weather.native_visibility is None
    assert weather.native_wind_gust_speed is None
    assert mapped["data"]["gust_speed_kilometre"] == 36
    assert weather.available

    collector.last_update_success = False
    assert not weather.available
    collector.last_update_success = True
    assert weather.available


@pytest.mark.asyncio
async def test_weather_daily_forecast_builds_expected_dicts():
    collector = _collector(
        daily_forecasts_data={
            "metadata": {},
            "data": [
                {
                    "date": "2024-01-01T00:00:00+00:00",
                    "temp_max": 31,
                    "temp_min": 24,
                    "icon_descriptor": "sunny",
                    "rain_amount_max": 5,
                    "rain_chance": 60,
                }
            ],
        },
    )
    weather = WeatherDaily(_hass_data(collector), "Home")

    assert await weather.async_forecast_daily() == [
        {
            "datetime": "2024-01-01T09:30:00",
            "native_temperature": 31,
            "condition": "sunny",
            "native_templow": 24,
            "native_precipitation": 5,
            "precipitation_probability": 60,
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_date", "mapped_date", "local_datetime"),
    [
        ("2026-07-22", "2026-07-22T00:00:00Z", "2026-07-22T08:00:00"),
        ("20260722", "2026-07-22T00:00:00Z", "2026-07-22T08:00:00"),
        ("2026-W30-3", "2026-07-22T00:00:00Z", "2026-07-22T08:00:00"),
        ("2026-07-21T16:00:00Z", "2026-07-21T16:00:00Z", "2026-07-22T00:00:00"),
        (
            "2026-07-22T00:00:00+08:00",
            "2026-07-22T00:00:00+08:00",
            "2026-07-22T00:00:00",
        ),
    ],
)
async def test_daily_forecast_dates_work_for_weather_and_current_condition(
    source_date, mapped_date, local_datetime
):
    assert valid_date(source_date)
    daily = NewApiPayloadMapper.forecasts_to_legacy(
        {
            "fcst": {
                "daily": [
                    {
                        "date_utc": source_date,
                        "atm": {"surf_air": {"weather": {"icon_code": 1}}},
                    }
                ]
            }
        },
        None,
        None,
        None,
        None,
    )["daily_forecasts_data"]
    assert daily["data"][0]["date"] == mapped_date

    now = datetime(2026, 7, 22, 3, tzinfo=UTC)
    cache = {"daily_forecasts": {"timestamp": now.timestamp()}}
    collector = _collector(
        daily_forecasts_data=daily,
        locations_data={"data": {"timezone": "Australia/Perth"}},
        _cache=cache,
    )
    forecast = await WeatherDaily(_hass_data(collector), "Home").async_forecast_daily()

    assert forecast[0]["datetime"] == local_datetime
    assert resolve_condition(daily, None, cache, "Australia/Perth", {"sunny"}, now) == (
        None,
        "unavailable",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("time", "code", "astronomy_kind", "expected_condition", "expected_icon"),
    [
        ("2026-07-21T19:00:00+00:00", 1, "valid", "clear-night", "mdi:weather-night"),
        ("2026-07-22T00:00:00+00:00", 1, "valid", "sunny", "mdi:weather-sunny"),
        ("2026-07-22T09:00:00+00:00", 1, "valid", "clear-night", "mdi:weather-night"),
        ("2026-07-21T19:00:00+00:00", 2, "missing", "clear-night", "mdi:weather-night"),
        ("2026-07-21T19:00:00+00:00", 1, "invalid", "sunny", "mdi:weather-sunny"),
    ],
)
async def test_weather_current_and_daily_conditions_are_independent(
    monkeypatch, time, code, astronomy_kind, expected_condition, expected_icon
):
    now = datetime.fromisoformat(time)
    daily = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "atm": {"surf_air": {"weather": {"icon_code": code}}},
                }
            ]
        }
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-21T14:00:00Z",
                    "astro": {
                        "sunrise_utc": "2026-07-21T21:00:00Z",
                        "sunset_utc": "2026-07-22T08:00:00Z",
                    },
                }
            ]
        }
    }
    if astronomy_kind == "missing":
        astronomy = None
    elif astronomy_kind == "invalid":
        astronomy["fcst"]["daily"][0]["astro"]["sunset_utc"] = "2026-07-21T20:00:00Z"
    mapped = NewApiPayloadMapper.forecasts_to_legacy(
        daily,
        None,
        None,
        astronomy,
        None,
        now=now,
        forecast_timezone="Australia/Brisbane",
    )["daily_forecasts_data"]
    # Current weather comes from a separate hour, never the daily icon.
    hourly = {
        "data": [
            {
                "time": now.replace(minute=0, second=0).isoformat(),
                "icon_descriptor": "clear" if code == 2 else "sunny",
            }
        ]
    }
    collector = _collector(
        daily_forecasts_data=mapped,
        hourly_forecasts_data=hourly,
        locations_data={"data": {"timezone": "Australia/Brisbane"}},
        _cache={
            key: {"timestamp": now.timestamp()}
            for key in ("daily_forecasts", "hourly_forecasts")
        },
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(weather_platform, "datetime", FrozenDateTime)
    weather = WeatherDaily(_hass_data(collector), "Home")

    assert weather.condition == expected_condition
    assert weather.icon == expected_icon
    assert weather.extra_state_attributes["condition_source"] == "hourly"
    assert (await weather.async_forecast_daily())[0]["condition"] == "sunny"
    assert mapped["data"][0]["mdi_icon"] == "mdi:weather-sunny"
    for key, expected in (
        ("icon_descriptor", "sunny"),
        ("mdi_icon", "mdi:weather-sunny"),
    ):
        sensor = ForecastSensor(
            _hass_data(collector), "Home", 0, key, SensorEntityDescription(key=key)
        )
        assert sensor.native_value == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_night", "is_daytime"), [(True, False), (False, True), (None, None)]
)
async def test_weather_hourly_forecast_builds_expected_dicts(is_night, is_daytime):
    collector = _collector(
        hourly_forecasts_data={
            "metadata": {},
            "data": [
                {
                    "time": "2024-01-01T12:00:00+00:00",
                    "temp": 29,
                    "icon_descriptor": "cloudy",
                    "rain_amount_max": 2,
                    "rain_chance": 30,
                    "wind_direction": 150,
                    "wind_speed_kilometre": 18,
                    "wind_gust_speed_kilometre": 28,
                    "relative_humidity": 55,
                    "uv": 4,
                    "is_night": is_night,
                }
            ],
        },
    )
    weather = WeatherHourly(_hass_data(collector), "Home")

    assert await weather.async_forecast_hourly() == [
        {
            "datetime": "2024-01-01T21:30:00",
            "native_temperature": 29,
            "condition": "cloudy",
            "native_precipitation": 2,
            "precipitation_probability": 30,
            "wind_bearing": 150,
            "native_wind_speed": 18,
            "native_wind_gust_speed": 28,
            "humidity": 55,
            "uv_index": 4,
            "is_daytime": is_daytime,
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_data", ["astronomy", "timezone"])
async def test_weather_hourly_forecast_preserves_unknown_daytime(missing_data):
    hourly = {
        "fcst": [
            {
                "1hourly": [
                    {
                        "time_utc": "2026-07-22T00:00:00Z",
                        "atm": {"surf_air": {"temp_cel": 29}},
                    }
                ]
            }
        ]
    }
    astronomy = {
        "fcst": {
            "daily": [
                {
                    "date_utc": "2026-07-22",
                    "astro": {
                        "sunrise_utc": "2026-07-21T21:00:00Z",
                        "sunset_utc": "2026-07-22T08:00:00Z",
                    },
                }
            ]
        }
    }
    if missing_data == "astronomy":
        hourly["meta"] = {"local_timezone": "Australia/Darwin"}
        astronomy = None

    mapped = NewApiPayloadMapper.forecasts_to_legacy(
        None, hourly, None, astronomy, None
    )["hourly_forecasts_data"]
    assert mapped["data"][0]["is_night"] is None

    # The place timezone remains available for formatting forecast timestamps.
    collector = _collector(hourly_forecasts_data=mapped)
    forecasts = await WeatherHourly(
        _hass_data(collector), "Home"
    ).async_forecast_hourly()

    assert len(forecasts) == 1
    assert forecasts[0]["datetime"] == "2026-07-22T09:30:00"
    assert forecasts[0]["native_temperature"] == 29
    assert forecasts[0]["is_daytime"] is None


@pytest.mark.asyncio
async def test_weather_forecasts_allow_missing_condition():
    collector = _collector(
        daily_forecasts_data={
            "data": [
                {
                    "date": "2024-01-01T00:00:00Z",
                    "temp_max": 31,
                    "temp_min": 24,
                    "icon_descriptor": None,
                    "rain_amount_max": None,
                    "rain_chance": None,
                }
            ]
        },
        hourly_forecasts_data={
            "data": [
                {
                    "time": "2024-01-01T00:00:00Z",
                    "temp": 29,
                    "icon_descriptor": None,
                    "rain_amount_max": None,
                    "rain_chance": None,
                    "wind_direction": None,
                    "wind_speed_kilometre": None,
                    "wind_gust_speed_kilometre": None,
                    "relative_humidity": None,
                    "uv": None,
                    "is_night": None,
                }
            ]
        },
    )
    data = _hass_data(collector)

    assert (await WeatherDaily(data, "Home").async_forecast_daily())[0][
        "condition"
    ] is None
    assert (await WeatherHourly(data, "Home").async_forecast_hourly())[0][
        "condition"
    ] is None


@pytest.mark.asyncio
async def test_weather_hourly_forecast_trims_only_trailing_empty_rows():
    base = {
        "icon_descriptor": None,
        "rain_amount_min": None,
        "rain_amount_max": None,
        "rain_chance": None,
        "wind_direction": None,
        "wind_speed_kilometre": None,
        "wind_gust_speed_kilometre": None,
        "uv": None,
        "is_night": True,
    }
    collector = _collector(
        hourly_forecasts_data={
            "data": [
                {
                    **base,
                    "time": "2024-01-01T00:00:00Z",
                    "temp": 20,
                    "relative_humidity": 50,
                },
                {
                    **base,
                    "time": "2024-01-01T01:00:00Z",
                    "temp": None,
                    "relative_humidity": None,
                },
                {
                    **base,
                    "time": "2024-01-01T02:00:00Z",
                    "temp": 21,
                    "relative_humidity": 51,
                },
                {
                    **base,
                    "time": "2024-01-01T03:00:00Z",
                    "temp": 22,
                    "relative_humidity": None,
                },
                {
                    **base,
                    "time": "2024-01-01T04:00:00Z",
                    "temp": None,
                    "relative_humidity": None,
                },
                {
                    **base,
                    "time": "2024-01-01T05:00:00Z",
                    "temp": None,
                    "relative_humidity": None,
                },
            ]
        },
    )

    forecasts = await WeatherHourly(
        _hass_data(collector), "Home"
    ).async_forecast_hourly()

    assert [forecast["datetime"] for forecast in forecasts] == [
        "2024-01-01T09:30:00",
        "2024-01-01T10:30:00",
        "2024-01-01T11:30:00",
        "2024-01-01T12:30:00",
    ]


@pytest.mark.asyncio
async def test_weather_forecast_requires_place_details():
    collector = _collector(locations_data=None)
    weather = WeatherDaily(_hass_data(collector), "Home")

    with pytest.raises(RuntimeError, match="BoM place details are not loaded"):
        await weather.async_forecast_daily()


def test_observation_attributes_require_place_details():
    collector = _collector(locations_data=None)
    sensor = ObservationSensor(
        _hass_data(collector), "Home", "temp", SensorEntityDescription(key="temp")
    )

    with pytest.raises(RuntimeError, match="BoM place details are not loaded"):
        _ = sensor.extra_state_attributes


def test_observation_sensor_state_and_attributes_for_temperature_and_dew_point():
    collector = _collector(
        observations_data={
            "data": {
                "temp": 25,
                "humidity": 75,
                "max_temp": {"value": 30, "time": "2024-01-01T00:30:00+00:00"},
                "min_temp": {"value": 18, "time": "2024-01-01T00:30:00+00:00"},
                "station": {"id": "abc"},
            },
            "metadata": {"source": "test"},
        },
    )
    hass_data = _hass_data(
        collector,
        {
            "temp": 25,
            "dew_point": 20.3,
            "max_temp": 30,
        },
    )
    temp_sensor = ObservationSensor(
        hass_data, "Home", "temp", SensorEntityDescription(key="temp")
    )
    dew_sensor = ObservationSensor(
        hass_data, "Home", "dew_point", SensorEntityDescription(key="dew_point")
    )
    max_sensor = ObservationSensor(
        hass_data, "Home", "max_temp", SensorEntityDescription(key="max_temp")
    )

    assert temp_sensor.state == 25
    assert dew_sensor.state == 20.3
    assert max_sensor.state == 30
    assert (
        max_sensor.extra_state_attributes["time_observed"]
        == "2024-01-01T10:00:00+09:30"
    )
    assert max_sensor.extra_state_attributes["id"] == "abc"


@pytest.mark.parametrize("entity_class", [WeatherDaily, WeatherHourly])
def test_weather_dew_point_does_not_override_observation_sensor(entity_class):
    mapped = NewApiPayloadMapper.observations_to_legacy(
        {},
        {
            "obs": {
                "temp": {
                    "dry_bulb_1min_cel": 25,
                    "rel_hum_percent": 75,
                    "dew_pnt_1min_cel": 17.5,
                },
            }
        },
    )
    NewApiCollector._flatten_observations(mapped["data"])
    collector = _collector(observations_data=mapped)
    coordinator_data = NewApiCollector._coordinator_data(collector)
    hass_data = _hass_data(collector, coordinator_data)
    weather = entity_class(hass_data, "Darwin")
    sensor = ObservationSensor(
        hass_data, "Darwin", "dew_point", SensorEntityDescription(key="dew_point")
    )

    assert weather.native_dew_point == 17.5
    assert sensor.state == 20.3
    assert sensor.native_value == 20.3
    assert "dew_point" not in coordinator_data


def _observation_sensor(sensor_name):
    return ObservationSensor(
        _hass_data(_collector()),
        "Home",
        sensor_name,
        SensorEntityDescription(key=sensor_name),
    )


def test_observation_sensor_name_keeps_lowercase_after_digits():
    assert _observation_sensor("rain_since_9am").name == "Home Rain Since 9am"


@pytest.mark.parametrize(
    "sensor_name", [description.key for description in OBSERVATION_SENSOR_TYPES]
)
def test_observation_sensor_name_change_does_not_change_entity_ids(sensor_name):
    previous_name = f"Home {sensor_name.replace('_', ' ').title()}"
    name = _observation_sensor(sensor_name).name

    assert slugify(name) == slugify(previous_name)
    if sensor_name != "rain_since_9am":
        assert name == previous_name


@pytest.mark.asyncio
async def test_sensor_registers_coordinator_listener_once(monkeypatch):
    listeners = []
    collector = _collector()

    def async_add_listener(callback, context=None):
        listeners.append(callback)
        return lambda: None

    sensor = ObservationSensor(
        _hass_data(collector, add_listener=async_add_listener),
        "Home",
        "temp",
        SensorEntityDescription(key="temp"),
    )
    monkeypatch.setattr(sensor, "_update_callback", lambda: None)

    await sensor.async_added_to_hass()

    assert len(listeners) == 1


@pytest.mark.parametrize(
    ("day", "key", "expected"),
    [
        (0, "temp_max", 22),
        (1, "temp_max", 30),
        (1, "rain_chance", 0),
        (2, "temp_max", None),
        (1, "missing", None),
    ],
)
def test_forecast_native_value_uses_selected_day(day, key, expected):
    collector = _collector(
        daily_forecasts_data={
            "metadata": {},
            "data": [
                {"temp_max": 22, "rain_chance": 50},
                {"temp_max": 30, "rain_chance": 0},
            ],
        }
    )
    sensor = ForecastSensor(
        _hass_data(collector, {"temp_max": 22, "rain_chance": 50}),
        "Home",
        day,
        key,
        SensorEntityDescription(key=key),
    )

    assert sensor.native_value == expected


def _uv_forecast_sensor(uv_start_time, uv_end_time):
    collector = _collector(
        locations_data={"data": {"timezone": "Australia/Melbourne"}},
        daily_forecasts_data={
            "metadata": {},
            "data": [
                {
                    "uv_category": "moderate",
                    "uv_start_time": uv_start_time,
                    "uv_end_time": uv_end_time,
                    "uv_max_index": 4,
                }
            ],
        },
    )
    return ForecastSensor(
        _hass_data(collector),
        "Home",
        0,
        "uv_forecast",
        SensorEntityDescription(key="uv_forecast"),
    )


def test_forecast_sensor_uv_state_is_unavailable_without_end_time():
    sensor = _uv_forecast_sensor("2026-04-05T23:10:00Z", None)
    assert sensor.state is None
    assert sensor.native_value is None


def test_forecast_sensor_uv_state_formats_localized_times():
    sensor = _uv_forecast_sensor("2026-04-05T23:10:00Z", "2026-04-06T04:20:00Z")
    expected = (
        "Sun protection recommended from 9:10am to 2:20pm, "
        "UV Index predicted to reach 4 [Moderate]"
    )
    assert sensor.native_value == expected
    assert sensor.state == expected


@pytest.mark.parametrize("period_key", ["uv_start_time", "uv_end_time"])
@pytest.mark.parametrize("invalid_value", ["invalid", "", 123, True, [], {}])
def test_forecast_sensor_uv_native_value_invalid_period(period_key, invalid_value):
    sensor = _uv_forecast_sensor("2026-04-05T23:10:00Z", "2026-04-06T04:20:00Z")
    sensor.collector.daily_forecasts_data["data"][0][period_key] = invalid_value

    assert sensor.native_value is None
    assert sensor.state is None


def test_forecast_sensor_uv_native_value_without_protection_period():
    sensor = _uv_forecast_sensor(None, None)
    expected = "Sun protection not required, UV Index predicted to reach 4 [Moderate]"
    assert sensor.native_value == expected
    assert sensor.state == expected


@pytest.mark.parametrize("missing_key", ["uv_category", "uv_start_time"])
def test_forecast_sensor_uv_native_value_without_required_field(missing_key):
    sensor = _uv_forecast_sensor(None, None)
    del sensor.collector.daily_forecasts_data["data"][0][missing_key]
    assert sensor.native_value is None
    assert sensor.state is None


@pytest.mark.parametrize(
    "key",
    [
        "uv_start_time",
        "uv_end_time",
        "astronomical_sunrise_time",
        "astronomical_sunset_time",
    ],
)
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("2026-01-05T23:10:00Z", "2026-01-06T10:10:00+11:00"),
        ("2026-04-05T23:10:00Z", "2026-04-06T09:10:00+10:00"),
    ],
)
def test_forecast_sensor_timestamp_native_value_is_localized_datetime(
    key, source, expected
):
    collector = _collector(
        locations_data={"data": {"timezone": "Australia/Melbourne"}},
        daily_forecasts_data={"metadata": {}, "data": [{}, {key: source}]},
    )
    description = next(item for item in FORECAST_SENSOR_TYPES if item.key == key)
    sensor = ForecastSensor(_hass_data(collector), "Home", 1, key, description)

    value = sensor.native_value
    assert isinstance(value, datetime)
    assert value.tzinfo is not None
    assert value.isoformat() == expected
    # Home Assistant owns the final ISO 8601 state representation; the local
    # timezone in native_value and the instant it represents are preserved.
    assert datetime.fromisoformat(sensor.state) == value


@pytest.mark.parametrize(
    "row", [{}, {"uv_start_time": None}, {"uv_start_time": "invalid"}]
)
def test_forecast_sensor_timestamp_native_value_unknown(row):
    collector = _collector(daily_forecasts_data={"metadata": {}, "data": [row]})
    description = next(
        item for item in FORECAST_SENSOR_TYPES if item.key == "uv_start_time"
    )
    sensor = ForecastSensor(
        _hass_data(collector), "Home", 0, description.key, description
    )

    assert sensor.native_value is None
    assert sensor.state is None


@pytest.mark.parametrize(
    ("key", "source", "expected"),
    [
        ("uv_category", "veryhigh", "Very High"),
        ("extended_text", "x" * 260, "x" * 251 + "..."),
    ],
)
def test_forecast_sensor_native_value_preserves_state_formatting(key, source, expected):
    collector = _collector(
        daily_forecasts_data={"metadata": {}, "data": [{key: source}]}
    )
    sensor = ForecastSensor(
        _hass_data(collector), "Home", 0, key, SensorEntityDescription(key=key)
    )

    assert sensor.native_value == expected
    assert sensor.state == expected


def _attribute_isolation_hass_data():
    collector = _collector(
        warnings_update_success=True,
        warnings_data={
            "metadata": {
                "source": "warnings",
                "response_timestamp": "2026-12-20T00:00:00Z",
            },
            "data": [{"id": "IDS21013", "type": "heatwave_warning"}],
        },
        daily_forecasts_data={
            "metadata": {
                "source": "forecast",
                "response_timestamp": "2026-12-20T01:00:00Z",
            },
            "data": [
                {
                    "date": "2026-12-20T00:00:00Z",
                    "temp_max": 31,
                    "now_temp_now": 27,
                }
            ],
        },
        locations_data={"data": {"timezone": "Australia/Brisbane"}},
    )
    return _hass_data(collector, {"warnings": 1, "now_temp_now": 27})


@pytest.mark.parametrize("sensor_type", ["warnings", "now_later"])
def test_sensor_attributes_do_not_mutate_collector_metadata_or_forecast_sibling(
    sensor_type,
):
    hass_data = _attribute_isolation_hass_data()
    collector = hass_data["collector"]
    original_warning_metadata = deepcopy(collector.warnings_data["metadata"])
    original_forecast_metadata = deepcopy(collector.daily_forecasts_data["metadata"])
    original_warnings = deepcopy(collector.warnings_data["data"])

    sibling = ForecastSensor(
        hass_data,
        "Home",
        0,
        "temp_max",
        next(item for item in FORECAST_SENSOR_TYPES if item.key == "temp_max"),
    )
    sibling_before = sibling.extra_state_attributes

    if sensor_type == "warnings":
        sensor = WarningsSensor(
            hass_data,
            "Home",
            "warnings",
            next(item for item in WARNING_SENSOR_TYPES if item.key == "warnings"),
        )
        metadata = collector.warnings_data["metadata"]
        source = "warnings"
    else:
        sensor = NowLaterSensor(
            hass_data,
            "Home",
            "now_temp_now",
            next(item for item in FORECAST_SENSOR_TYPES if item.key == "now_temp_now"),
        )
        metadata = collector.daily_forecasts_data["metadata"]
        source = "forecast"

    for _ in range(3):
        attributes = sensor.extra_state_attributes
        assert attributes is not metadata
        assert attributes["source"] == source
        assert attributes[ATTR_ATTRIBUTION] == ATTRIBUTION
        if sensor_type == "warnings":
            assert attributes["warnings"] is collector.warnings_data["data"]
            assert attributes["warnings"] == original_warnings
        else:
            assert sensor.native_value == 27
            assert "warnings" not in attributes

        assert collector.warnings_data["metadata"] == original_warning_metadata
        assert collector.daily_forecasts_data["metadata"] == original_forecast_metadata
        assert collector.warnings_data["data"] == original_warnings
        assert sibling.extra_state_attributes == sibling_before

    assert ATTR_ATTRIBUTION not in original_warning_metadata
    assert ATTR_ATTRIBUTION not in original_forecast_metadata
    assert "warnings" not in original_warning_metadata
    assert ATTR_DATE in sibling_before


@pytest.mark.parametrize(
    ("rating", "category", "expected_colours"),
    [
        ("High", {"default_colour": "#fedd3a", "text": "High"}, ("#fedd3a", "#000000")),
        (
            "Catastrophic",
            {"default_colour": "#ad1234", "text": "Catastrophic"},
            ("#ad1234", "#ffffff"),
        ),
        (None, {"default_colour": "#fedd3a", "text": "High"}, None),
        ("High", None, None),
        ("High", {"text": "High"}, None),
    ],
)
def test_forecast_fire_danger_colours_independent_of_state_reads(
    rating, category, expected_colours
):
    hass_data = _attribute_isolation_hass_data()
    row = hass_data["collector"].daily_forecasts_data["data"][0]
    row["fire_danger"] = rating
    row["fire_danger_category"] = category
    sensor = ForecastSensor(
        hass_data, "Home", 0, "fire_danger", SensorEntityDescription(key="fire_danger")
    )

    # State must not be a prerequisite for complete, correct attributes.
    before_state = sensor.extra_state_attributes
    _ = sensor.state
    after_state = sensor.extra_state_attributes
    assert before_state == after_state
    assert before_state["source"] == "forecast"
    if expected_colours is None:
        assert "color_fill" not in before_state
        assert "color_text" not in before_state
    else:
        assert (
            before_state["color_fill"],
            before_state["color_text"],
        ) == expected_colours

    # A subsequent forecast without a rating must not retain old colours.
    row["fire_danger"] = None
    cleared = sensor.extra_state_attributes
    assert "color_fill" not in cleared
    assert "color_text" not in cleared


@pytest.mark.asyncio
async def test_sensor_manual_update_requests_coordinator_refresh():
    collector = _collector()
    collector.async_update = AsyncMock()
    coordinator = SimpleNamespace(
        data={},
        last_update_success=True,
        async_add_listener=lambda *_args, **_kwargs: None,
        async_request_refresh=AsyncMock(),
    )
    sensor = ObservationSensor(
        {"collector": collector, "coordinator": coordinator},
        "Home",
        "temp",
        SensorEntityDescription(key="temp"),
    )

    await sensor.async_update()

    coordinator.async_request_refresh.assert_awaited_once_with()
    collector.async_update.assert_not_awaited()


@pytest.mark.asyncio
async def test_sensor_uses_shared_coordinator_subscription(monkeypatch):
    listeners = []
    unsubscribes = []

    def async_add_listener(callback, context=None):
        listeners.append(callback)

        def unsubscribe():
            listeners.remove(callback)

        unsubscribes.append(unsubscribe)
        return unsubscribe

    collector = _collector(observations_data={"metadata": {}, "data": {"temp": 21}})
    coordinator = SimpleNamespace(
        data={"temp": 21},
        last_update_success=True,
        async_add_listener=async_add_listener,
    )
    hass_data = {"collector": collector, "coordinator": coordinator}
    first = ObservationSensor(
        hass_data, "Home", "temp", SensorEntityDescription(key="temp")
    )
    second = ObservationSensor(
        hass_data, "Home", "temp", SensorEntityDescription(key="temp")
    )
    writes = {"first": 0, "second": 0}
    monkeypatch.setattr(
        first,
        "async_write_ha_state",
        lambda: writes.__setitem__("first", writes["first"] + 1),
    )
    monkeypatch.setattr(
        second,
        "async_write_ha_state",
        lambda: writes.__setitem__("second", writes["second"] + 1),
    )

    await first.async_added_to_hass()
    await second.async_added_to_hass()

    assert len(listeners) == 2
    assert writes == {"first": 1, "second": 1}

    collector.observations_data = {"metadata": {}, "data": {"temp": 22}}
    for listener in listeners:
        listener()

    assert writes == {"first": 2, "second": 2}

    assert len(first._on_remove) == 1
    first.hass = _coordinator_hass()
    await first.async_remove()
    assert len(listeners) == 1

    collector.observations_data = {"metadata": {}, "data": {"temp": 23}}
    listeners[0]()

    assert writes == {"first": 2, "second": 3}


@pytest.mark.asyncio
async def test_two_entities_share_one_manual_refresh_and_removal(monkeypatch):
    collector = _collector(observations_data={"metadata": {}, "data": {"temp": 21}})
    collector.async_update = AsyncMock(return_value={"temp": 22})
    hass = _coordinator_hass()
    monkeypatch.setattr(
        "homeassistant.helpers.frame.report_usage",
        lambda *args, **kwargs: None,
        raising=False,
    )
    coordinator = BomDataUpdateCoordinator(hass, collector)
    hass_data = {"collector": collector, "coordinator": coordinator}
    first = ObservationSensor(
        hass_data, "Home", "temp", SensorEntityDescription(key="temp")
    )
    second = ObservationSensor(
        hass_data, "Home", "temp", SensorEntityDescription(key="temp")
    )
    writes = {"first": 0, "second": 0}
    monkeypatch.setattr(
        first,
        "async_write_ha_state",
        lambda: writes.__setitem__("first", writes["first"] + 1),
    )
    monkeypatch.setattr(
        second,
        "async_write_ha_state",
        lambda: writes.__setitem__("second", writes["second"] + 1),
    )

    await first.async_added_to_hass()
    await second.async_added_to_hass()

    assert len(coordinator._listeners) == 2
    assert writes == {"first": 1, "second": 1}

    await first.async_update()
    assert collector.async_update.await_count == 1

    await first.async_update()
    assert collector.async_update.await_count == 1

    collector.observations_data = {"metadata": {}, "data": {"temp": 22}}
    coordinator.async_update_listeners()
    assert writes == {"first": 2, "second": 2}

    first.hass = hass
    await first.async_remove()
    assert len(coordinator._listeners) == 1

    collector.observations_data = {"metadata": {}, "data": {"temp": 23}}
    coordinator.async_update_listeners()
    assert writes == {"first": 2, "second": 3}
