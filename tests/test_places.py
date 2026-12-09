"""Tests for BoM place search and legacy-location matching."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.places import (
    candidate_label,
    find_unambiguous_nearby_place,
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
