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
        if not valid_coordinates(latitude, longitude):
            continue
        usable.append(candidate)
    return usable


def forecast_location(location: dict[str, Any]) -> dict[str, Any]:
    """Extract and validate the grid and timezone used by forecast requests."""
    grid = location["gridcells"]["forecast"]
    timezone = location["timezone"]
    if not all(type(grid[key]) is int and grid[key] >= 0 for key in ("x", "y")):
        raise ValueError("Invalid BoM forecast grid")
    if not isinstance(timezone, str) or not timezone:
        raise ValueError("Invalid BoM timezone")
    return {
        "gridcells": {"forecast": {"x": grid["x"], "y": grid["y"]}},
        "timezone": timezone,
    }


async def resolve_coordinates(
    client: NewApiClient, latitude: float, longitude: float
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Resolve coordinates once, with station-filtered canonical place details."""
    if not valid_coordinates(latitude, longitude):
        raise ValueError("Invalid coordinates")
    result = await client.search_coordinates(latitude, longitude)
    match = result["place"]
    place_id = match["id"]
    distance = match["distance"]
    if (
        not isinstance(place_id, str)
        or not place_id
        or not isinstance(distance, (int, float))
        or isinstance(distance, bool)
        or not math.isfinite(distance)
        or distance < 0
    ):
        raise ValueError("Invalid BoM coordinate match")
    # Match the website's grid selection for remote locations. Text areas and
    # station candidates still come from the canonical named place.
    override = (
        forecast_location(result["coordinate_information"])
        if distance > 12000
        else None
    )
    details = await client.place_details(place_id)
    place = details["place"]
    if place["id"] != place_id or not place["name"]:
        raise ValueError("Invalid BoM place details")
    if override is None:
        forecast_location(place)
    return place, override


def candidate_label(candidate: dict[str, Any]) -> str:
    """Create a readable place selector label."""
    state = candidate.get("state")
    suffix = f", {state}" if state else ""
    return f"{candidate['name']}{suffix}"


def distance_km(latitude: float, longitude: float, candidate: dict[str, Any]) -> float:
    """Calculate distance from coordinates to a candidate place in kilometres."""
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
    return 6371 * 2 * math.asin(math.sqrt(min(1.0, haversine)))


def find_unambiguous_nearby_place(
    candidates: list[dict[str, Any]], latitude: float, longitude: float
) -> dict[str, Any] | None:
    """Find a clearly nearest candidate near a saved legacy coordinate."""
    if not valid_coordinates(latitude, longitude):
        return None
    ranked = sorted(
        (
            (distance_km(latitude, longitude, candidate), candidate)
            for candidate in candidates
        ),
        key=lambda item: item[0],
    )
    if not ranked or ranked[0][0] > MAX_AUTOMATIC_MATCH_DISTANCE_KM:
        return None
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < MIN_AUTOMATIC_MATCH_GAP_KM:
        return None
    return ranked[0][1]


def observation_stations(place: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return distinct station candidates, nearest first."""
    hierarchy = place.get("location_hierarchy") or {}
    nearby = hierarchy.get("nearby")
    if not isinstance(nearby, list):
        nearby = []
    stations = {}
    for station in [hierarchy.get("nearest"), *nearby]:
        if not isinstance(station, dict) or not station.get("id"):
            continue
        if station.get("type", "bom_stn") != "bom_stn":
            continue
        station_id = str(station["id"])
        if station_id.isascii() and station_id.isdigit():
            stations.setdefault(station_id, station)
    return stations
