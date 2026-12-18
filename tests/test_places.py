"""Tests for BoM place search and legacy-location matching."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.places import (
    candidate_label,
    find_unambiguous_nearby_place,
    search_places,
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


@pytest.mark.asyncio
async def test_place_search_filters_invalid_candidates_and_preserves_order():
    first = candidate("p1", "Darwin", -12.46, 130.84)
    second = candidate("p2", "Palmerston", -12.49, 130.98)
    client = SimpleNamespace(
        autocomplete_places=AsyncMock(
            return_value={
                "candidates": [
                    None,
                    candidate("", "Missing ID", -12.46, 130.84),
                    first,
                    candidate("p3", "", -12.46, 130.84),
                    candidate("p4", "Invalid latitude", 91, 130.84),
                    candidate("p5", "Invalid longitude", -12.46, 181),
                    candidate("p6", "Nonfinite", float("nan"), 130.84),
                    {"id": "p7", "name": "Missing coordinates"},
                    second,
                ]
            }
        )
    )

    assert await search_places(client, "  Darwin  ") == [first, second]
    client.autocomplete_places.assert_awaited_once_with("Darwin")


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [None, [], "candidates", 0])
async def test_place_search_returns_empty_for_non_mapping_response(response):
    """A malformed autocomplete payload is a recoverable empty result, not AttributeError."""
    client = SimpleNamespace(autocomplete_places=AsyncMock(return_value=response))

    assert await search_places(client, "Darwin") == []


@pytest.mark.asyncio
async def test_blank_place_search_does_not_call_api():
    client = SimpleNamespace(autocomplete_places=AsyncMock())

    assert await search_places(client, "   ") == []
    client.autocomplete_places.assert_not_awaited()


@pytest.mark.asyncio
async def test_place_search_excludes_station_results():
    """Laverton: autocomplete also returns stations, which have no place details."""
    vic = {
        **candidate("bvic_pt037", "Laverton", -37.86, 144.77, "VIC"),
        "type": "place",
    }
    vic_station = {**candidate("87031", "Laverton", -37.86, 144.76, "VIC")}
    vic_station["type"] = "bom_stn"
    wa = {**candidate("bwa_pt037", "Laverton", -28.63, 122.4, "WA"), "type": "place"}
    wa_station = {**candidate("12305", "Laverton", -28.62, 122.42, "WA")}
    wa_station["type"] = "bom_stn"
    client = SimpleNamespace(
        autocomplete_places=AsyncMock(
            return_value={"candidates": [vic, vic_station, wa, wa_station]}
        )
    )

    assert await search_places(client, "Laverton") == [vic, wa]
