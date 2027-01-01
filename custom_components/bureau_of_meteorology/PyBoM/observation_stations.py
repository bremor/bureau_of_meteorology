"""Observation station candidates and shared observation eligibility checks."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

from .api_client import BoMApiError, NewApiClient
from .mapping_utils import parse_utc_timestamp
from .payload_validation import mapping_or_none, valid_numbers

MAX_OBSERVATION_AGE = 30 * 60
# BoM may stamp observations at the next ten-minute boundary, ahead of the clock.
# A 12-minute allowance leaves headroom for publish latency and host clock drift.
MAX_FUTURE_OBSERVATION_SKEW = 12 * 60
MAX_CONFIRMATION_REQUESTS = 3
StationAvailability = Literal["available", "unusable", "unconfirmed"]


def observation_rejection(
    payload: Any, *, now: float
) -> tuple[str | None, float | None]:
    """Return a safe rejection reason and observation age without payload values."""
    if not isinstance(payload, dict):
        return "response is not an object", None
    if not isinstance(payload.get("obs"), dict):
        return "obs is missing or not an object", None
    observation = payload["obs"]
    timestamp = parse_utc_timestamp(observation.get("datetime_utc"))
    age = now - timestamp.timestamp() if timestamp is not None else None
    for key in ("wind", "temp", "precip"):
        if not mapping_or_none(observation.get(key)):
            return f"obs.{key} is not an object or null", age
    temperature_fields = (
        "dry_bulb_1min_cel",
        "apparent_1min_cel",
        "dry_bulb_max_cel",
        "dry_bulb_min_cel",
    )
    temperatures = observation.get("temp") or {}
    for key in temperature_fields:
        if not valid_numbers(temperatures, (key,)):
            return f"obs.temp.{key} is not a finite number or null", age
    station = payload.get("stn")
    if not mapping_or_none(station):
        return "stn is not an object or null", age
    if station is not None and not mapping_or_none(station.get("identity")):
        return "stn.identity is not an object or null", age
    if temperatures.get("dry_bulb_1min_cel") is None:
        return "obs.temp.dry_bulb_1min_cel is missing or null", age
    if age is None:
        return "obs.datetime_utc is missing or invalid", None
    if age < -MAX_FUTURE_OBSERVATION_SKEW:
        return "observation timestamp is in the future", age
    if age > MAX_OBSERVATION_AGE:
        return f"observation is older than {MAX_OBSERVATION_AGE} seconds", age
    return None, age


def eligible_observations(payload: Any, *, now: float) -> bool:
    """Check whether observations meet the current collector freshness policy."""
    reason, _age = observation_rejection(payload, now=now)
    return reason is None


def normalize_station_id(value: Any) -> str | None:
    """Normalize numeric station identifiers for comparisons."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    station_id = str(value).strip()
    if not station_id.isascii() or not station_id.isdigit():
        return None
    return station_id.lstrip("0") or "0"


@dataclass(frozen=True)
class StationCandidate:
    """Station metadata and its configuration-time availability assessment."""

    station: dict[str, Any]
    availability: StationAvailability


def observation_stations(place: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return distinct station candidates in nearest-first API order."""
    hierarchy = place.get("location_hierarchy")
    if not isinstance(hierarchy, dict):
        return {}
    nearby = hierarchy.get("nearby")
    if not isinstance(nearby, list):
        nearby = []
    candidates = {}
    for station in [hierarchy.get("nearest"), *nearby]:
        if not isinstance(station, dict) or station.get("type", "bom_stn") != "bom_stn":
            continue
        station_id = normalize_station_id(station.get("id"))
        if station_id is not None:
            candidates.setdefault(station_id, station)
    return candidates


def with_additional_stations(
    place: dict[str, Any], additional: dict[str, Any]
) -> dict[str, Any]:
    """Return ``place`` with another place response's stations added as nearby.

    The original nearest station is kept, so automatic selection is unchanged,
    and a station in both responses keeps the original response's metadata.
    """
    hierarchy = place.get("location_hierarchy")
    hierarchy = dict(hierarchy) if isinstance(hierarchy, dict) else {}
    nearby = hierarchy.get("nearby")
    nearby = list(nearby) if isinstance(nearby, list) else []
    nearby += observation_stations(additional).values()
    hierarchy["nearby"] = nearby
    return {**place, "location_hierarchy": hierarchy}


def _observation_station_id(payload: Any) -> str | None:
    """Extract the station identity without assuming a well-formed payload."""
    station = payload.get("stn") if isinstance(payload, dict) else None
    identity = station.get("identity") if isinstance(station, dict) else None
    if not isinstance(identity, dict):
        return None
    return normalize_station_id(identity.get("bom_stn_num"))


async def validate_observation_stations(
    client: NewApiClient, place: dict[str, Any]
) -> dict[str, StationCandidate]:
    """Assess stations during configuration, excluding confirmed individual 404s.

    Batch omissions are unconfirmed, not 404s. Confirm at most three omitted
    stations per invocation, in API candidate order. Batch or individual
    transport failures propagate; callers must retain existing configuration.
    No results are persisted and no periodic validation is scheduled.
    """
    candidates = observation_stations(place)
    if not candidates:
        return {}

    batch = await client.latest_observations_list(
        [str(station["id"]).strip() for station in candidates.values()]
    )
    rows = batch.get("obs_list") if isinstance(batch, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Invalid BoM nearby observations response")  # noqa: TRY004

    seen = set()
    usable = set()
    for row in rows:
        station_id = _observation_station_id(row)
        if station_id is None or station_id not in candidates:
            continue
        seen.add(station_id)
        if eligible_observations(row, now=time.time()):
            usable.add(station_id)

    result = {}
    confirmations = 0
    for station_id, station in candidates.items():
        availability: StationAvailability = "unconfirmed"
        if station_id in usable:
            availability = "available"
        elif station_id in seen:
            availability = "unusable"
        elif confirmations < MAX_CONFIRMATION_REQUESTS:
            confirmations += 1
            try:
                observation = await client.latest_observations(
                    str(station["id"]).strip()
                )
            except BoMApiError as err:
                if err.status != 404:
                    raise
                continue
            observed_id = _observation_station_id(observation)
            if observed_id is None or observed_id == station_id:
                availability = (
                    "available"
                    if eligible_observations(observation, now=time.time())
                    else "unusable"
                )
        result[station_id] = StationCandidate(station, availability)
    return result
