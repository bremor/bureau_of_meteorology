"""Helpers for selecting and migrating canonical BoM places."""

from __future__ import annotations

import math
from typing import Any

from .api_client import NewApiClient

MAX_AUTOMATIC_MATCH_DISTANCE_KM = 10
MIN_AUTOMATIC_MATCH_GAP_KM = 2


def valid_coordinates(latitude: Any, longitude: Any) -> bool:
    """Accept only finite numeric coordinates within geographic bounds."""
    return (
        isinstance(latitude, (int, float))
        and not isinstance(latitude, bool)
        and isinstance(longitude, (int, float))
        and not isinstance(longitude, bool)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    )


async def search_places(client: NewApiClient, query: str) -> list[dict[str, Any]]:
    """Return usable autocomplete candidates."""
    if not query.strip():
        return []
    response = await client.autocomplete_places(query.strip())
    candidates = response.get("candidates", [])
    if not isinstance(candidates, list):
        return []
    usable = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not candidate.get("id"):
            continue
        coordinate = candidate.get("coordinate")
        if not candidate.get("name") or not isinstance(coordinate, dict):
            continue
        try:
            latitude = float(coordinate["latitude"])
            longitude = float(coordinate["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            continue
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            continue
        usable.append(candidate)
    return usable


async def resolve_coordinates(
    client: NewApiClient, latitude: float, longitude: float
) -> tuple[dict[str, Any], int | float, dict[str, Any] | None]:
    """Return canonical place, match distance in metres and coordinate metadata.

    Fetch station-filtered details rather than relying on the search response's
    location hierarchy. Forecast grid selection is handled separately.
    """
    if not valid_coordinates(latitude, longitude):
        raise ValueError("Invalid coordinates")

    result = await client.search_coordinates(latitude, longitude)
    match = result.get("place") if isinstance(result, dict) else None
    if not isinstance(match, dict):
        # Treat missing or malformed API matches as resolution failures.
        raise ValueError("No BoM place found for coordinates")  # noqa: TRY004
    place_id = match.get("id")
    distance = match.get("distance")
    if (
        not isinstance(place_id, str)
        or not place_id.strip()
        or not isinstance(distance, (int, float))
        or isinstance(distance, bool)
        or not 0 <= distance < math.inf
    ):
        raise ValueError("Invalid BoM coordinate match")

    coordinate_info = result.get("coordinate_information")
    if coordinate_info is not None and not isinstance(coordinate_info, dict):
        raise ValueError("Invalid BoM coordinate information")

    details = await client.place_details(place_id)
    place = details.get("place") if isinstance(details, dict) else None
    if (
        not isinstance(place, dict)
        or place.get("id") != place_id
        or not isinstance(place.get("name"), str)
        or not place["name"].strip()
    ):
        raise ValueError("Invalid BoM place details")
    return place, distance, coordinate_info


def candidate_label(candidate: dict[str, Any]) -> str:
    """Create a readable place selector label."""
    state = candidate.get("state")
    suffix = f", {state}" if state else ""
    return f"{candidate['name']}{suffix}"


def _distance_km(latitude: float, longitude: float, candidate: dict[str, Any]) -> float:
    coordinate = candidate["coordinate"]
    candidate_latitude = float(coordinate["latitude"])
    candidate_longitude = float(coordinate["longitude"])
    latitude_radians = math.radians(latitude)
    candidate_latitude_radians = math.radians(candidate_latitude)
    delta_latitude = candidate_latitude_radians - latitude_radians
    delta_longitude = math.radians(candidate_longitude - longitude)
    haversine = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(latitude_radians)
        * math.cos(candidate_latitude_radians)
        * math.sin(delta_longitude / 2) ** 2
    )
    return 6371 * 2 * math.asin(math.sqrt(haversine))


def find_unambiguous_nearby_place(
    candidates: list[dict[str, Any]], latitude: float, longitude: float
) -> dict[str, Any] | None:
    """Find a clearly nearest candidate near a saved legacy coordinate."""
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None
    ranked = sorted(
        (
            (_distance_km(latitude, longitude, candidate), candidate)
            for candidate in candidates
        ),
        key=lambda item: item[0],
    )
    if not ranked or ranked[0][0] > MAX_AUTOMATIC_MATCH_DISTANCE_KM:
        return None
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < MIN_AUTOMATIC_MATCH_GAP_KM:
        return None
    return ranked[0][1]
