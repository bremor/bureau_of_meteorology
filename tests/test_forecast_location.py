"""Tests for configuration-time forecast grid selection and validation."""

import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, call

import aiohttp
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError
from custom_components.bureau_of_meteorology.PyBoM.places import (
    forecast_location,
    select_forecast_location,
)


@pytest.fixture
def named_place():
    return {
        "id": "p1",
        "name": "Example",
        "gridcells": {"forecast": {"x": 1, "y": 2}},
        "timezone": "Australia/Brisbane",
        "location_hierarchy": {"nearest": {"id": "12345"}},
    }


@pytest.fixture
def coordinate_info():
    return {
        "gridcells": {"forecast": {"x": 3, "y": 4}},
        "timezone": "Australia/Darwin",
    }


@pytest.fixture
def client():
    api = AsyncMock()
    api.daily_forecasts.return_value = {
        "fcst": {"daily": [{"date_utc": "2026-12-10"}]},
    }
    api.hourly_forecasts.return_value = {
        "fcst": [{"1hourly": [{"time_utc": "2026-12-10T00:00:00Z"}]}],
    }
    return api


@pytest.mark.parametrize(
    ("distance", "use_coordinate"),
    [(None, False), (0, False), (11999.9, False), (12000, False), (12000.1, True)],
)
@pytest.mark.asyncio
async def test_selects_preferred_grid(
    client, named_place, coordinate_info, distance, use_coordinate
):
    original = deepcopy(named_place)
    expected = forecast_location(coordinate_info if use_coordinate else named_place)
    grid = expected["gridcells"]["forecast"]
    args = (grid["x"], grid["y"], expected["timezone"])

    assert (
        await select_forecast_location(
            client, named_place, distance=distance, coordinate_info=coordinate_info
        )
        == expected
    )
    assert client.mock_calls == [
        call.daily_forecasts(*args),
        call.hourly_forecasts(*args),
    ]
    assert named_place == original


@pytest.mark.asyncio
async def test_named_place_only(client, named_place):
    assert await select_forecast_location(client, named_place) == forecast_location(
        named_place
    )
    client.daily_forecasts.assert_awaited_once_with(1, 2, "Australia/Brisbane")
    client.hourly_forecasts.assert_awaited_once_with(1, 2, "Australia/Brisbane")


@pytest.mark.parametrize("distance", [12000, 12001])
@pytest.mark.parametrize("endpoint", ["daily_forecasts", "hourly_forecasts"])
@pytest.mark.asyncio
async def test_404_tries_other_grid(
    client, named_place, coordinate_info, distance, endpoint
):
    named_args = (1, 2, "Australia/Brisbane")
    coordinate_args = (3, 4, "Australia/Darwin")
    first, second = (
        (named_args, coordinate_args)
        if distance <= 12000
        else (coordinate_args, named_args)
    )
    method = getattr(client, endpoint)
    method.side_effect = [BoMApiError(404, "forecast"), method.return_value]

    result = await select_forecast_location(
        client, named_place, distance=distance, coordinate_info=coordinate_info
    )

    expected = coordinate_info if distance <= 12000 else named_place
    assert result == forecast_location(expected)
    expected_calls = [call.daily_forecasts(*first)]
    if endpoint == "hourly_forecasts":
        expected_calls.append(call.hourly_forecasts(*first))
    expected_calls.extend(
        [call.daily_forecasts(*second), call.hourly_forecasts(*second)]
    )
    assert client.mock_calls == expected_calls


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
@pytest.mark.parametrize("endpoint", ["daily_forecasts", "hourly_forecasts"])
@pytest.mark.asyncio
async def test_non_404_does_not_switch_grid(
    client, named_place, coordinate_info, status, endpoint
):
    error = BoMApiError(status, "forecast")
    getattr(client, endpoint).side_effect = error

    with pytest.raises(BoMApiError) as caught:
        await select_forecast_location(
            client, named_place, distance=12001, coordinate_info=coordinate_info
        )

    assert caught.value is error
    client.daily_forecasts.assert_awaited_once_with(3, 4, "Australia/Darwin")
    if endpoint == "daily_forecasts":
        client.hourly_forecasts.assert_not_awaited()
    else:
        client.hourly_forecasts.assert_awaited_once_with(3, 4, "Australia/Darwin")


@pytest.mark.parametrize("error", [TimeoutError(), aiohttp.ClientConnectionError()])
@pytest.mark.asyncio
async def test_transport_failure_does_not_switch_grid(
    client, named_place, coordinate_info, error
):
    client.daily_forecasts.side_effect = error

    with pytest.raises(type(error)):
        await select_forecast_location(
            client, named_place, distance=12001, coordinate_info=coordinate_info
        )

    client.daily_forecasts.assert_awaited_once_with(3, 4, "Australia/Darwin")
    client.hourly_forecasts.assert_not_awaited()


@pytest.mark.parametrize(
    ("endpoint", "payload", "message"),
    [
        ("daily_forecasts", {}, "daily"),
        ("daily_forecasts", {"fcst": {"daily": []}}, "daily"),
        ("daily_forecasts", {"fcst": {"daily": [{"date_utc": "bad"}]}}, "daily"),
        ("hourly_forecasts", {"fcst": []}, "hourly"),
        ("hourly_forecasts", {"fcst": [{"1hourly": "bad"}]}, "hourly"),
        (
            "hourly_forecasts",
            {"fcst": [{"1hourly": [{"time_utc": "bad"}]}]},
            "hourly",
        ),
    ],
)
@pytest.mark.asyncio
async def test_invalid_payload_is_not_validated_or_silently_replaced(
    client, named_place, coordinate_info, endpoint, payload, message
):
    getattr(client, endpoint).return_value = payload

    with pytest.raises(ValueError, match=f"Invalid BoM {message} forecast"):
        await select_forecast_location(
            client, named_place, distance=12000, coordinate_info=coordinate_info
        )

    client.daily_forecasts.assert_awaited_once_with(1, 2, "Australia/Brisbane")
    if endpoint == "daily_forecasts":
        client.hourly_forecasts.assert_not_awaited()
    else:
        client.hourly_forecasts.assert_awaited_once_with(1, 2, "Australia/Brisbane")


@pytest.mark.parametrize("alternative", [None, {}, "duplicate"])
@pytest.mark.asyncio
async def test_404_without_distinct_valid_alternative(client, named_place, alternative):
    if alternative == "duplicate":
        alternative = forecast_location(named_place)
    error = BoMApiError(404, "forecast")
    client.daily_forecasts.side_effect = error

    with pytest.raises(BoMApiError) as caught:
        await select_forecast_location(client, named_place, coordinate_info=alternative)

    assert caught.value is error
    client.daily_forecasts.assert_awaited_once_with(1, 2, "Australia/Brisbane")
    client.hourly_forecasts.assert_not_awaited()


@pytest.mark.asyncio
async def test_both_grids_404(client, named_place, coordinate_info):
    client.daily_forecasts.side_effect = BoMApiError(404, "forecast")

    with pytest.raises(BoMApiError) as caught:
        await select_forecast_location(
            client, named_place, distance=12001, coordinate_info=coordinate_info
        )

    assert caught.value.status == 404
    assert client.daily_forecasts.await_args_list == [
        call(3, 4, "Australia/Darwin"),
        call(1, 2, "Australia/Brisbane"),
    ]
    client.hourly_forecasts.assert_not_awaited()


@pytest.mark.parametrize(
    "grid",
    [
        None,
        [],
        {},
        {"x": 1},
        {"x": True, "y": 2},
        {"x": 1.0, "y": 2},
        {"x": 1, "y": -1},
    ],
)
def test_invalid_grid(grid):
    with pytest.raises(ValueError, match="Invalid BoM forecast grid"):
        forecast_location({"gridcells": {"forecast": grid}, "timezone": "UTC"})


@pytest.mark.parametrize(
    "timezone", [None, "", " ", 42, "Not/A_Timezone", "/etc/localtime"]
)
def test_invalid_timezone(timezone):
    with pytest.raises(ValueError, match="Invalid BoM timezone"):
        forecast_location(
            {"gridcells": {"forecast": {"x": 1, "y": 2}}, "timezone": timezone}
        )


@pytest.mark.asyncio
async def test_remote_location_requires_coordinate_grid(client, named_place):
    with pytest.raises(ValueError, match="Invalid BoM forecast grid"):
        await select_forecast_location(client, named_place, distance=12001)

    client.daily_forecasts.assert_not_awaited()
    client.hourly_forecasts.assert_not_awaited()
