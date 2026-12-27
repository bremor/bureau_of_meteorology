"""Regression tests for SensorEntity state conversions and final properties."""

import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM

from custom_components.bureau_of_meteorology.const import (
    COLLECTOR,
    COORDINATOR,
    FORECAST_SENSOR_TYPES,
    OBSERVATION_SENSOR_TYPES,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.sensor import (
    ForecastSensor,
    NowLaterSensor,
    ObservationSensor,
    WarningsSensor,
    calculate_dew_point,
)


def _description(items, key):
    return next(item for item in items if item.key == key)


def _collector(observations=None, forecasts=None, warnings=None):
    return SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        observations_data={"metadata": {}, "data": observations or {}},
        daily_forecasts_data={"metadata": {}, "data": forecasts or []},
        warnings_data={"metadata": {}, "data": [] if warnings is None else warnings},
        locations_data={"data": {"timezone": "Australia/Melbourne"}},
    )


def _hass_data(collector, coordinator_data=None):
    coordinator = SimpleNamespace(data=coordinator_data or {}, last_update_success=True)
    return {COLLECTOR: collector, COORDINATOR: coordinator}


def _temperature_sensor(platform, value):
    if platform == "observation":
        collector = _collector(observations={"temp": value})
        return ObservationSensor(
            _hass_data(collector, {"temp": -99}),
            "Home",
            "temp",
            _description(OBSERVATION_SENSOR_TYPES, "temp"),
        )
    collector = _collector(forecasts=[{"temp_max": value}])
    return ForecastSensor(
        _hass_data(collector, {"temp_max": -99}),
        "Home",
        0,
        "temp_max",
        _description(FORECAST_SENSOR_TYPES, "temp_max"),
    )


@pytest.mark.parametrize("platform", ["observation", "forecast"])
@pytest.mark.parametrize(
    ("system", "entity_override", "expected_unit", "expected_state"),
    [
        (METRIC_SYSTEM, None, UnitOfTemperature.CELSIUS, 20.0),
        (US_CUSTOMARY_SYSTEM, None, UnitOfTemperature.FAHRENHEIT, 68.0),
        (
            METRIC_SYSTEM,
            UnitOfTemperature.FAHRENHEIT,
            UnitOfTemperature.FAHRENHEIT,
            68.0,
        ),
        (
            US_CUSTOMARY_SYSTEM,
            UnitOfTemperature.CELSIUS,
            UnitOfTemperature.CELSIUS,
            20.0,
        ),
    ],
    ids=["metric-default", "us-default", "fahrenheit-override", "celsius-override"],
)
def test_ha_converts_native_temperature_once(
    platform, system, entity_override, expected_unit, expected_state
):
    sensor = _temperature_sensor(platform, 20.0)
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=system))
    if entity_override is not None:
        # HA reads this field from the entity registry's sensor unit option.
        sensor._sensor_option_unit_of_measurement = entity_override

    assert sensor.native_value == 20.0
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert sensor.unit_of_measurement == expected_unit
    assert float(sensor.state) == pytest.approx(expected_state)
    assert sensor.state == SensorEntity.state.fget(sensor)


@pytest.mark.parametrize(
    "sensor_class",
    [ObservationSensor, ForecastSensor, NowLaterSensor, WarningsSensor],
)
def test_no_sensor_class_overrides_final_state_property(sensor_class):
    assert "state" not in vars(sensor_class)


@pytest.mark.parametrize("key, value", [("max_temp", 31.5), ("min_temp", 12.0)])
def test_observed_extremes_use_nested_native_reading(key, value):
    collector = _collector(
        observations={key: {"value": value, "time": "2026-01-01T00:00:00Z"}}
    )
    sensor = ObservationSensor(
        _hass_data(collector, {key: {"value": -999}}),
        "Home",
        key,
        _description(OBSERVATION_SENSOR_TYPES, key),
    )
    assert sensor.native_value == value
    assert sensor.unique_id == f"Home_{key}"


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"time": "2026-01-01T00:00:00Z"},
        {"value": None},
        {"value": float("nan")},
    ],
)
def test_missing_or_invalid_extreme_has_no_numeric_state(bad):
    collector = _collector(observations={"max_temp": bad})
    sensor = ObservationSensor(
        _hass_data(collector),
        "Home",
        "max_temp",
        _description(OBSERVATION_SENSOR_TYPES, "max_temp"),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    assert sensor.native_value is None
    assert sensor.state is None


@pytest.mark.parametrize(
    "temperature,humidity",
    [
        (None, 60),
        (20, None),
        (20, 0),
        (20, -1),
        (20, 101),
        (float("nan"), 60),
        (20, float("nan")),
        (20, "50"),
        (20, 1e-323),
    ],
)
def test_missing_or_invalid_dew_point_readings(temperature, humidity):
    collector = _collector(observations={"temp": temperature, "humidity": humidity})
    sensor = ObservationSensor(
        _hass_data(collector, {"dew_point": 99}),
        "Home",
        "dew_point",
        _description(OBSERVATION_SENSOR_TYPES, "dew_point"),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    assert sensor.native_value is None
    assert sensor.state is None
    assert calculate_dew_point(temperature, humidity) is None


def test_zero_humidity_is_valid_as_a_reading_but_not_a_dew_point():
    collector = _collector(observations={"temp": 20.0, "humidity": 0})
    data = _hass_data(collector)
    humidity_sensor = ObservationSensor(
        data, "Home", "humidity", _description(OBSERVATION_SENSOR_TYPES, "humidity")
    )
    dew_sensor = ObservationSensor(
        data, "Home", "dew_point", _description(OBSERVATION_SENSOR_TYPES, "dew_point")
    )
    humidity_sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    dew_sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    assert humidity_sensor.native_value == 0
    assert humidity_sensor.state == 0
    assert dew_sensor.native_value is None
    assert dew_sensor.state is None


@pytest.mark.parametrize("value", [None, "unknown", True, float("nan"), float("inf")])
def test_invalid_temperature_native_values_are_not_published(value):
    for platform in ("observation", "forecast"):
        sensor = _temperature_sensor(platform, value)
        sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
        assert sensor.native_value is None
        assert sensor.state is None


@pytest.mark.parametrize("warnings,expected", [([], 0), ([{"id": "A"}], 1)])
def test_warning_count_comes_from_warning_list(warnings, expected):
    collector = _collector(warnings=warnings)
    sensor = WarningsSensor(
        _hass_data(collector, {"warnings": -99}),
        "Home",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    assert sensor.native_value == expected
    assert sensor.state == expected
    assert sensor.available is True
    assert sensor.unique_id == "Home_warnings"


def test_missing_warning_list_does_not_imply_all_clear():
    collector = _collector()
    collector.warnings_data["data"] = None
    sensor = WarningsSensor(
        _hass_data(collector, {"warnings": 0}),
        "Home",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    assert sensor.native_value is None
    assert sensor.state is None


@pytest.mark.parametrize(
    "key,value",
    [
        ("now_now_label", "Now"),
        ("now_later_label", "Later"),
        ("now_temp_now", 20.0),
        ("now_temp_later", 24.0),
    ],
)
def test_now_later_native_values_preserve_fields_and_identity(key, value):
    collector = _collector(forecasts=[{key: value}])
    sensor = NowLaterSensor(
        _hass_data(collector, {key: "ignored"}),
        "Home",
        key,
        _description(FORECAST_SENSOR_TYPES, key),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
    assert sensor.native_value == value
    assert sensor.state == value
    assert sensor.unique_id == f"Home_{key}"


@pytest.mark.parametrize("rows", [[], [{}]])
def test_now_later_missing_readings(rows):
    collector = _collector(forecasts=rows)
    sensor = NowLaterSensor(
        _hass_data(collector),
        "Home",
        "now_temp_now",
        _description(FORECAST_SENSOR_TYPES, "now_temp_now"),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=METRIC_SYSTEM))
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
def test_timestamp_native_value_and_ha_final_state_represent_same_instant(key):
    collector = _collector(forecasts=[{key: "2026-04-05T23:10:00Z"}])
    sensor = ForecastSensor(
        _hass_data(collector),
        "Home",
        0,
        key,
        _description(FORECAST_SENSOR_TYPES, key),
    )
    raw = sensor.native_value
    assert isinstance(raw, datetime)
    assert raw.tzinfo is not None
    assert raw.astimezone(UTC) == datetime(2026, 4, 5, 23, 10, tzinfo=UTC)
    assert datetime.fromisoformat(sensor.state) == raw
    assert sensor.unique_id == f"Home_0_{key}"


@pytest.mark.parametrize(
    ("system", "unit", "expected"),
    [
        (METRIC_SYSTEM, UnitOfTemperature.CELSIUS, 20.0),
        (US_CUSTOMARY_SYSTEM, UnitOfTemperature.FAHRENHEIT, 68.0),
    ],
)
def test_now_temperature_respects_system_units(system, unit, expected):
    collector = _collector(forecasts=[{"now_temp_now": 20.0}])
    sensor = NowLaterSensor(
        _hass_data(collector),
        "Home",
        "now_temp_now",
        _description(FORECAST_SENSOR_TYPES, "now_temp_now"),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=system))

    assert sensor.native_value == 20.0
    assert sensor.unit_of_measurement == unit
    assert float(sensor.state) == pytest.approx(expected)


@pytest.mark.parametrize("key", ["max_temp", "min_temp"])
def test_observed_extreme_converts_without_using_coordinator_value(key):
    collector = _collector(observations={key: {"value": 20.0}})
    sensor = ObservationSensor(
        _hass_data(collector, {key: -99}),
        "Home",
        key,
        _description(OBSERVATION_SENSOR_TYPES, key),
    )
    sensor.hass = SimpleNamespace(config=SimpleNamespace(units=US_CUSTOMARY_SYSTEM))

    assert sensor.native_value == 20.0
    assert sensor.unit_of_measurement == UnitOfTemperature.FAHRENHEIT
    assert float(sensor.state) == pytest.approx(68.0)
