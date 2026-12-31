"""Map station observations to the legacy payload without HTTP dependencies."""

import math
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .mapping_utils import (
    response_timestamp,
    speed_mps_to_kmh,
    speed_mps_to_knots,
    wind_direction_from_degrees,
)


def _optional_measurement(group, key, *, minimum=None):
    """Return a finite numeric observation, without coercing invalid values."""
    value = group.get(key) if isinstance(group, dict) else None
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and (minimum is None or value >= minimum)
    ):
        return value
    return None


def _round_observation_temperature(temperature):
    if temperature is None:
        return None
    try:
        rounded = Decimal(str(temperature)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, ValueError):
        return None
    return float(rounded)


def map_observations(
    place_details,
    observation_payload,
    *,
    selected_station=None,
    timestamp=response_timestamp,
):
    """Convert a station observation to the legacy observations structure."""
    place = place_details.get("place", {})
    nearest = (
        selected_station
        if selected_station is not None
        else (place.get("location_hierarchy", {}) or {}).get("nearest") or {}
    )
    observation = observation_payload.get("obs", {})
    station = observation_payload.get("stn") or {}
    identity = station.get("identity") or {}
    wind = observation.get("wind") or {}
    temp = observation.get("temp") or {}
    precip = observation.get("precip") or {}
    speed = (
        wind.get("speed_10m_mps")
        if wind.get("speed_10m_mps") is not None
        else wind.get("speed_10m_avg_mps")
    )
    current_gust = _optional_measurement(wind, "gust_speed_10m_mps", minimum=0)
    gust = (
        current_gust
        if current_gust is not None
        else _optional_measurement(wind, "gust_speed_10m_max_mps", minimum=0)
    )
    visibility = _optional_measurement(
        observation.get("visibility"), "horiz_m", minimum=0
    )

    return {
        "metadata": {
            "response_timestamp": timestamp(),
            "issue_time": observation.get("datetime_utc"),
            "observation_time": observation.get("datetime_utc"),
        },
        "data": {
            "temp": temp.get("dry_bulb_1min_cel"),
            "temp_feels_like": _round_observation_temperature(
                temp.get("apparent_1min_cel")
            ),
            "weather_dew_point": _optional_measurement(temp, "dew_pnt_1min_cel"),
            "pressure_msl": _optional_measurement(
                observation.get("pres"), "msl_hpa", minimum=0
            ),
            "visibility_kilometre": None if visibility is None else visibility / 1000,
            "current_gust_speed_kilometre": speed_mps_to_kmh(current_gust),
            "wind": {
                "speed_kilometre": speed_mps_to_kmh(speed),
                "speed_knot": speed_mps_to_knots(speed),
                "direction": wind.get("dirn_10m_ord")
                or wind_direction_from_degrees(wind.get("dirn_10m_deg_t")),
            },
            "gust": {
                "speed_kilometre": speed_mps_to_kmh(gust),
                "speed_knot": speed_mps_to_knots(gust),
            },
            "max_temp": {
                "time": temp.get("dry_bulb_max_time_utc"),
                "value": temp.get("dry_bulb_max_cel"),
            },
            "min_temp": {
                "time": temp.get("dry_bulb_min_time_utc"),
                "value": temp.get("dry_bulb_min_cel"),
            },
            "rain_since_9am": precip.get("since_0900lct_total_mm"),
            "humidity": temp.get("rel_hum_percent"),
            "station": {
                "bom_id": str(identity.get("bom_stn_num") or nearest.get("id")),
                "name": identity.get("bom_stn_name") or nearest.get("name"),
                "distance": nearest.get("distance"),
            },
        },
    }
