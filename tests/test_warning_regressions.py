"""Regression coverage for the warning entity on the active data path."""

from types import SimpleNamespace

from custom_components.bureau_of_meteorology.const import (
    ATTRIBUTION,
    COLLECTOR,
    COORDINATOR,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.sensor import WarningsSensor


def test_warning_sensor_exposes_new_api_payload_and_availability():
    warnings = [{"id": "warning-1", "title": "Synthetic warning"}]
    collector = SimpleNamespace(
        last_update_success=True,
        warnings_update_success=True,
        warnings_data={
            "metadata": {"source": "synthetic"},
            "data": warnings,
        },
    )
    coordinator = SimpleNamespace(last_update_success=True, data={"warnings": 1})
    sensor = WarningsSensor(
        {COLLECTOR: collector, COORDINATOR: coordinator},
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )

    assert sensor.available is True
    assert sensor.state == 1
    assert sensor.native_value == 1
    assert sensor.extra_state_attributes == {
        "source": "synthetic",
        "warnings": warnings,
        "attribution": ATTRIBUTION,
    }

    collector.warnings_update_success = False
    assert sensor.available is False
    collector.warnings_update_success = True
    collector.last_update_success = False
    assert sensor.available is False
    collector.last_update_success = True
    coordinator.last_update_success = False
    assert sensor.available is False
