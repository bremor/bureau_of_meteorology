"""Tests for BoM place search and legacy-location matching."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.places import (
    candidate_label,
    find_unambiguous_nearby_place,
    observation_stations,
    resolve_coordinates,
    valid_coordinates,
)


def candidate(place_id, name, latitude, longitude, state="NT"):
    return {
        "id": place_id,
        "name": name,
        "state": state,
        "coordinate": {"latitude": latitude, "longitude": longitude},
    }


def test_legacy_location_matches_only_a_clear_nearby_candidate():
    nearest = candidate("p1", "Darwin", -12.46, 130.84)
    distant = candidate("p2", "Palmerston", -12.49, 130.98)

    assert find_unambiguous_nearby_place([distant, nearest], -12.46, 130.84) == nearest


def test_legacy_location_does_not_guess_between_nearby_candidates():
    candidates = [
        candidate("p1", "Darwin City", -12.46, 130.84),
        candidate("p2", "Darwin Waterfront", -12.461, 130.841),
    ]

    assert find_unambiguous_nearby_place(candidates, -12.46, 130.84) is None


def test_legacy_location_does_not_match_a_distant_candidate():
    assert (
        find_unambiguous_nearby_place(
            [candidate("p1", "Darwin", -12.46, 130.84)], -33.86, 151.2
        )
        is None
    )


def test_candidate_label_includes_state_when_available():
    assert candidate_label(candidate("p1", "Darwin", -12.46, 130.84)) == "Darwin, NT"


def test_valid_coordinates_rejects_invalid_values():
    assert valid_coordinates(-27.4123, 153.0123)
    assert valid_coordinates(0, 0)
    for latitude, longitude in [
        (float("nan"), 153),
        (-27, float("inf")),
        (91, 153),
        (-27, 181),
        (True, 153),
        (None, 153),
        ("-27", 153),
    ]:
        assert not valid_coordinates(latitude, longitude)


@pytest.mark.asyncio
@pytest.mark.parametrize("distance", [51, 12000, 12001])
async def test_resolve_coordinates_uses_filtered_details_and_remote_grid(distance):
    client = AsyncMock()
    place = candidate("p1", "Example", -12.46, 130.84)
    place.update(
        {
            "distance": distance,
            "gridcells": {"forecast": {"x": 1, "y": 2}},
            "timezone": "Australia/Darwin",
        }
    )
    coordinate_info = {
        "gridcells": {"forecast": {"x": 3, "y": 4}},
        "timezone": "Australia/Darwin",
    }
    client.search_coordinates.return_value = {
        "place": {
            **place,
            "location_hierarchy": {"nearest": {"id": "suburb", "type": "place"}},
        },
        "coordinate_information": coordinate_info,
    }
    details = {
        **place,
        "location_hierarchy": {"nearest": {"id": "12345", "type": "bom_stn"}},
    }
    client.place_details.return_value = {"place": details}
    resolved, override = await resolve_coordinates(client, -12.461234, 130.844321)
    assert resolved == details
    assert list(observation_stations(resolved)) == ["12345"]
    assert override == (coordinate_info if distance > 12000 else None)
    client.search_coordinates.assert_awaited_once_with(-12.461234, 130.844321)
    client.place_details.assert_awaited_once_with("p1")
    client.autocomplete_places.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"place": None},
        {"place": {"id": "p1", "distance": -1}},
        {"place": {"id": "p1", "distance": 12001}},
    ],
)
async def test_resolve_coordinates_rejects_incomplete_response(payload):
    client = AsyncMock()
    client.search_coordinates.return_value = payload
    with pytest.raises((KeyError, TypeError, ValueError)):
        await resolve_coordinates(client, -12.46, 130.84)
    client.place_details.assert_not_awaited()
