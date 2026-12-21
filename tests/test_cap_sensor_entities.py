"""Entity and setup regression tests for optional CAP warning sensors."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.components.sensor import SensorEntityDescription

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.binary_sensor import (
    CapWarningsBinarySensor,
)
from custom_components.bureau_of_meteorology.binary_sensor import (
    async_setup_entry as setup_binary,
)
from custom_components.bureau_of_meteorology.const import DOMAIN
from custom_components.bureau_of_meteorology.sensor import ActiveWarningsSensor
from custom_components.bureau_of_meteorology.sensor import (
    async_setup_entry as setup_sensor,
)


@pytest.fixture
def warning():
    return {
        "id": "IDV21013",
        "phase": "alert",
        "severity_code": ["SEV"],
        "type": "heatwave_warning",
        "title": "Heatwave warning",
        "sub_title": "Victoria",
        "expires_datetime_utc": "2099-12-21T09:44:18Z",
        "summary": "Severe heatwave conditions",
    }


def hass_data(warnings):
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={"metadata": {}, "data": warnings},
    )
    coordinator = SimpleNamespace(data={}, last_update_success=True)
    return {"collector": collector, "coordinator": coordinator}


def test_entities_share_source_and_do_not_mutate(warning):
    data = hass_data([warning])
    sensor = ActiveWarningsSensor(
        data,
        "St Kilda West",
        "active_warnings",
        SensorEntityDescription(key="active_warnings"),
    )
    binary = CapWarningsBinarySensor(data, "St Kilda West")

    assert sensor.unique_id == "St Kilda West_active_warnings"
    assert binary.unique_id == "St Kilda West_cap_warnings"
    assert sensor.native_value == 1
    assert binary.is_on
    assert sensor.extra_state_attributes["active_warnings"][0]["rank"] == 3
    assert binary.extra_state_attributes["awareness_type"] == "5; high-temperature"
    assert binary.extra_state_attributes["awareness_level"] == "3; orange; Severe"
    assert "rank" not in warning
    assert sensor.available and binary.available


def test_empty_and_failed_warning_fetch(warning):
    data = hass_data([])
    sensor = ActiveWarningsSensor(
        data,
        "Home",
        "active_warnings",
        SensorEntityDescription(key="active_warnings"),
    )
    binary = CapWarningsBinarySensor(data, "Home")
    assert sensor.native_value == 0
    assert sensor.extra_state_attributes["active_warnings"] == []
    assert binary.is_on is False
    assert binary.extra_state_attributes["warning_count"] == 0

    data["collector"].warnings_update_success = False
    assert not sensor.available
    assert not binary.available


@pytest.mark.asyncio
async def test_optional_creation_once_per_location(warning):
    data = hass_data([warning])
    hass = SimpleNamespace(data={DOMAIN: {"entry": data}})
    entry = SimpleNamespace(
        entry_id="entry",
        data={"warnings_create": True, "warnings_basename": "St Kilda West"},
        options={
            "active_warnings_create": True,
            "cap_warnings_create": True,
            "forecasts_basename": "St Kilda West",
        },
    )
    sensors = []
    binary_sensors = []
    await setup_sensor(hass, entry, lambda entities, **kwargs: sensors.extend(entities))
    await setup_binary(
        hass, entry, lambda entities, **kwargs: binary_sensors.extend(entities)
    )
    assert sum(isinstance(item, ActiveWarningsSensor) for item in sensors) == 1
    assert (
        sum(isinstance(item, CapWarningsBinarySensor) for item in binary_sensors) == 1
    )

    entry.options["active_warnings_create"] = False
    entry.options["cap_warnings_create"] = False
    sensors.clear()
    binary_sensors.clear()
    await setup_sensor(hass, entry, lambda entities, **kwargs: sensors.extend(entities))
    await setup_binary(
        hass, entry, lambda entities, **kwargs: binary_sensors.extend(entities)
    )
    assert not any(isinstance(item, ActiveWarningsSensor) for item in sensors)
    assert binary_sensors == []
