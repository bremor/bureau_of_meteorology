"""Baseline regressions for the existing warning collector and sensor contract."""

from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warning_replay import BASELINE_SCENARIOS, replay  # noqa: E402
from custom_components.bureau_of_meteorology.const import (  # noqa: E402
    ATTRIBUTION,
    WARNING_SENSOR_TYPES,
)
from custom_components.bureau_of_meteorology.sensor import WarningsSensor  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", BASELINE_SCENARIOS)
async def test_warning_collector_replay(scenario):
    """Validate responses, cache, status, headers and exact request counts."""
    _, results = await replay(scenario)
    for result in results:
        assert result["passed"], result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "no-warnings",
        "single-warning",
        "multiple-warnings",
        "enrichment-single",
        "enrichment-multiple",
        "enrichment-partial-failure",
        "enrichment-extended-single",
        "enrichment-river-heights-single",
    ],
)
async def test_warning_sensor_contract(scenario):
    """Exercise the real sensor properties without starting HA."""
    collector, results = await replay(scenario)
    assert all(result["passed"] for result in results)
    expected = deepcopy(results[-1]["expected"])
    sensor = WarningsSensor(
        {
            "collector": collector,
            "coordinator": SimpleNamespace(last_update_success=True),
        },
        "Test",
        "warnings",
        WARNING_SENSOR_TYPES[0],
    )
    assert sensor.state == len(expected["data"])
    attributes = sensor.extra_state_attributes
    assert attributes["warnings"] == expected["data"]
    assert attributes["response_timestamp"] == expected["metadata"]["response_timestamp"]
    assert attributes["copyright"] == expected["metadata"]["copyright"]
    assert attributes["attribution"] == ATTRIBUTION
