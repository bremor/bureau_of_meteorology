"""Tests for coordinate-based BoM place resolution."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.api_client import BoMApiError
from custom_components.bureau_of_meteorology.PyBoM.places import (
    resolve_coordinates,
    valid_coordinates,
)


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(0, 0), (-90, -180), (90, 180), (-12.460834, 130.844442)],
)
def test_valid_coordinates(latitude, longitude):
    assert valid_coordinates(latitude, longitude)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (-91, 130),
        (91, 130),
        (-12, -181),
        (-12, 181),
        (float("nan"), 130),
        (-12, float("inf")),
        (True, 130),
        (-12, False),
        ("-12", 130),
        (-12, None),
    ],
)
async def test_invalid_coordinates_do_not_call_api(latitude, longitude):
    client = AsyncMock()

    assert not valid_coordinates(latitude, longitude)
    with pytest.raises(ValueError, match="Invalid coordinates"):
        await resolve_coordinates(client, latitude, longitude)

    client.search_coordinates.assert_not_awaited()
    client.place_details.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("distance", [0, 51.4, 12000, 12001])
async def test_resolve_coordinates_uses_canonical_place_details(distance):
    client = AsyncMock()
    coordinate_info = {
        "gridcells": {"forecast": {"x": 3, "y": 4}},
        "timezone": "Australia/Darwin",
    }
    client.search_coordinates.return_value = {
        "place": {
            "id": "p1",
            "distance": distance,
            "location_hierarchy": {"nearest": {"id": "p2", "type": "place"}},
        },
        "coordinate_information": coordinate_info,
    }
    canonical = {
        "id": "p1",
        "name": "Example",
        "gridcells": {"forecast": {"x": 1, "y": 2}},
        "timezone": "Australia/Darwin",
        "location_hierarchy": {"nearest": {"id": "12345", "type": "bom_stn"}},
    }
    client.place_details.return_value = {"place": canonical}

    result = await resolve_coordinates(client, -12.460834, 130.844442)

    assert result == (canonical, distance, coordinate_info)
    client.search_coordinates.assert_awaited_once_with(-12.460834, 130.844442)
    client.place_details.assert_awaited_once_with("p1")
    client.autocomplete_places.assert_not_awaited()


@pytest.mark.asyncio
async def test_resolve_coordinates_allows_absent_coordinate_metadata():
    client = AsyncMock()
    client.search_coordinates.return_value = {"place": {"id": "p1", "distance": 0}}
    canonical = {"id": "p1", "name": "Example"}
    client.place_details.return_value = {"place": canonical}

    assert await resolve_coordinates(client, -12, 130) == (canonical, 0, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"place": None},
        {"place": {"id": "", "distance": 0}},
        {"place": {"id": "p1"}},
        {"place": {"id": "p1", "distance": -1}},
        {"place": {"id": "p1", "distance": True}},
        {"place": {"id": "p1", "distance": float("nan")}},
        {"place": {"id": "p1", "distance": float("inf")}},
        {"place": {"id": "p1", "distance": "51"}},
        {"place": {"id": "p1", "distance": 51}, "coordinate_information": []},
    ],
)
async def test_resolve_coordinates_rejects_invalid_search_response(payload):
    client = AsyncMock()
    client.search_coordinates.return_value = payload

    with pytest.raises(ValueError):
        await resolve_coordinates(client, -12, 130)

    client.place_details.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"place": None},
        {"place": {"id": "p2", "name": "Other"}},
        {"place": {"id": "p1", "name": " "}},
        {"place": {"id": "p1", "name": 123}},
    ],
)
async def test_resolve_coordinates_rejects_invalid_details(payload):
    client = AsyncMock()
    client.search_coordinates.return_value = {"place": {"id": "p1", "distance": 0}}
    client.place_details.return_value = payload

    with pytest.raises(ValueError, match="Invalid BoM place details"):
        await resolve_coordinates(client, -12, 130)

    client.place_details.assert_awaited_once_with("p1")


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["search_coordinates", "place_details"])
@pytest.mark.parametrize("status", [404, 429, 503])
async def test_resolve_coordinates_propagates_api_errors(method, status):
    client = AsyncMock()
    client.search_coordinates.return_value = {"place": {"id": "p1", "distance": 0}}
    error = BoMApiError(status, "https://example.invalid")
    getattr(client, method).side_effect = error

    with pytest.raises(BoMApiError) as caught:
        await resolve_coordinates(client, -12, 130)

    assert caught.value is error
    if method == "search_coordinates":
        client.place_details.assert_not_awaited()
    else:
        client.place_details.assert_awaited_once_with("p1")
