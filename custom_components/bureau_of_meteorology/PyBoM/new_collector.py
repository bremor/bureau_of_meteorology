"""Collect and adapt data from BoM's place/grid/station API."""

from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import aiohttp

from .api_client import (
    BoMApiError,
    NewApiClient,
    NewApiPayloadMapper,
    _parse_utc_timestamp,
)

_LOGGER = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_DELAY_BASE = 2
MIN_UPDATE_INTERVAL = 5 * 60
MAX_OBSERVATION_AGE = 30 * 60


def _valid_date(value: Any) -> bool:
    if _parse_utc_timestamp(value) is not None:
        return True
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def _mapping_or_none(value: Any) -> bool:
    return value is None or isinstance(value, dict)


def _valid_observations(payload: Any) -> bool:
    if not isinstance(payload, dict) or not isinstance(payload.get("obs"), dict):
        return False
    observation = payload["obs"]
    station = payload.get("stn")
    return (
        all(
            _mapping_or_none(observation.get(key)) for key in ("wind", "temp", "precip")
        )
        and _valid_numbers(
            observation.get("temp") or {},
            (
                "dry_bulb_1min_cel",
                "apparent_1min_cel",
                "dry_bulb_max_cel",
                "dry_bulb_min_cel",
            ),
        )
        and _mapping_or_none(station)
        and (station is None or _mapping_or_none(station.get("identity")))
    )


def _eligible_observations(payload: Any) -> bool:
    if not _valid_observations(payload):
        return False
    observation = payload["obs"]
    temperature = (observation.get("temp") or {}).get("dry_bulb_1min_cel")
    timestamp = _parse_utc_timestamp(observation.get("datetime_utc"))
    return (
        isinstance(temperature, (int, float))
        and not isinstance(temperature, bool)
        and math.isfinite(temperature)
        and timestamp is not None
        and 0 <= time.time() - timestamp.timestamp() <= MAX_OBSERVATION_AGE
    )


def _station_id(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    station_id = str(value).strip()
    if not station_id.isascii() or not station_id.isdigit():
        return None
    return station_id.lstrip("0") or "0"


def _valid_numbers(data: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return all(
        (value := data.get(key)) is None
        or (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
        for key in keys
    )


def _valid_air_fields(item: dict[str, Any]) -> bool:
    if not _mapping_or_none(item.get("atm")):
        return False
    air = item.get("atm") or {}
    if not _mapping_or_none(air.get("surf_air")):
        return False
    air = air.get("surf_air") or {}
    if not all(
        _mapping_or_none(air.get(key))
        for key in ("weather", "precip", "radiation", "wind")
    ):
        return False
    weather = air.get("weather") or {}
    icon_code = weather.get("icon_code")
    return (
        (icon_code is None or isinstance(icon_code, (str, int)))
        and _valid_numbers(
            air, ("temp_max_cel", "temp_min_cel", "temp_cel", "hum_relative_percent")
        )
        and _valid_numbers(
            air.get("precip") or {},
            (
                "exceeding_75percentchance_total_mm",
                "exceeding_25percentchance_total_mm",
                "exceeding_50percentchance_total_mm",
                "any_probability_percent",
                "precip_any_probability_percent",
            ),
        )
        and _valid_numbers(
            air.get("radiation") or {}, ("uv_clear_sky_max_code", "uv_clear_sky_code")
        )
        and _valid_numbers(
            air.get("wind") or {},
            ("dirn_10m_deg_t", "speed_10m_avg_mps", "gust_speed_10m_max_mps"),
        )
    )


def _valid_daily(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), dict)
        or not _mapping_or_none(payload.get("meta"))
    ):
        return False
    rows = payload["fcst"].get("daily")
    return (
        isinstance(rows, list)
        and bool(rows)
        and all(
            isinstance(item, dict)
            and _valid_date(item.get("date_utc"))
            and _valid_air_fields(item)
            for item in rows
        )
    )


def _valid_hourly(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), list)
        or not _mapping_or_none(payload.get("meta"))
    ):
        return False
    days = payload["fcst"]
    if not days or not all(
        isinstance(day, dict) and isinstance(day.get("1hourly", []), list)
        for day in days
    ):
        return False
    rows = [item for day in days for item in day.get("1hourly", [])]
    return bool(rows) and all(
        isinstance(item, dict)
        and _parse_utc_timestamp(item.get("time_utc")) is not None
        and _valid_air_fields(item)
        for item in rows
    )


def _valid_warnings(payload: Any) -> bool:
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("warnings"), list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and bool(item["id"].strip())
            for item in payload["warnings"]
        )
    )


def _valid_optional_daily(payload: Any) -> bool:
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("fcst"), dict)
        or not _mapping_or_none(payload.get("meta"))
    ):
        return False
    rows = payload["fcst"].get("daily")
    if not isinstance(rows, list):
        return False
    for row in rows:
        if (
            not isinstance(row, dict)
            or not _valid_air_fields(row)
            or (row.get("date_utc") is not None and not _valid_date(row["date_utc"]))
        ):
            return False
        if not _mapping_or_none(row.get("terr")):
            return False
        terrain = row.get("terr") or {}
        if not _mapping_or_none(row.get("astro")) or not _mapping_or_none(
            terrain.get("surf_land")
        ):
            return False
    return True


def _valid_three_hourly(payload: Any) -> bool:
    if not isinstance(payload, dict) or not isinstance(payload.get("fcst"), list):
        return False
    for day in payload["fcst"]:
        if not isinstance(day, dict) or not isinstance(day.get("3hourly", []), list):
            return False
        if not all(
            isinstance(row, dict)
            and _valid_air_fields(row)
            and all(
                row.get(key) is None or _parse_utc_timestamp(row[key]) is not None
                for key in ("start_time_utc", "end_time_utc")
            )
            for row in day.get("3hourly", [])
        ):
            return False
    return True


class NewApiCollector:
    """Fetch BoM data for a selected canonical place."""

    def __init__(
        self,
        client: NewApiClient,
        place_id: str,
        latitude: float,
        longitude: float,
    ) -> None:
        self.client = client
        self.place_id = place_id
        self.latitude = latitude
        self.longitude = longitude
        self.place_details: dict[str, Any] | None = None
        self.locations_data: dict[str, Any] | None = None
        self.observations_data: dict[str, Any] = {
            "metadata": {},
            "data": {
                "temp": None,
                "temp_feels_like": None,
                "max_temp": None,
                "min_temp": None,
                "rain_since_9am": None,
                "humidity": None,
                "station": {},
                "wind": {},
                "gust": {},
            },
        }
        self.daily_forecasts_data: dict[str, Any] = {"metadata": {}, "data": []}
        self.hourly_forecasts_data: dict[str, Any] = {"metadata": {}, "data": []}
        self.warnings_data: dict[str, Any] = {"metadata": {}, "data": []}
        self.last_update_success = False
        self.warnings_update_success = False
        self._cache: dict[str, dict[str, Any]] = {}
        self._last_update = 0.0

    async def _fetch(
        self,
        key: str,
        request: Callable[[], Awaitable[dict[str, Any]]],
        validator: Callable[[Any], bool] | None = None,
    ) -> tuple[dict[str, Any] | None, bool, bool]:
        for attempt in range(MAX_RETRIES):
            try:
                data = await request()
            except (aiohttp.ClientError, TimeoutError, BoMApiError) as err:
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAY_BASE**attempt
                    _LOGGER.warning(
                        "BoM %s request failed (%s/%s): %s; retrying in %s seconds",
                        key,
                        attempt + 1,
                        MAX_RETRIES,
                        err,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                _LOGGER.error("BoM %s request failed: %s", key, err)
                cached = self._cache.get(key)
                return (
                    (copy.deepcopy(cached["data"]), False, False)
                    if cached is not None
                    else (None, False, False)
                )

            if validator is not None and not validator(data):
                _LOGGER.error("BoM %s response is malformed or incomplete", key)
                cached = self._cache.get(key)
                return (
                    (copy.deepcopy(cached["data"]), False, True)
                    if cached is not None
                    else (None, False, True)
                )
            self._cache[key] = {"data": copy.deepcopy(data), "timestamp": time.time()}
            return data, True, False

        return None, False, False

    @staticmethod
    def _area_codes(place: dict[str, Any]) -> tuple[list[str], str | None]:
        hierarchy = place.get("location_hierarchy") or {}
        area_codes: list[str] = []
        for field in (
            "region",
            "public_district",
            "coast",
            "marine_coast",
            "fire_district",
            "metropolitan",
            "locality_fcst",
            "precis_fcst",
        ):
            areas = hierarchy.get(field)
            if isinstance(areas, dict):
                areas = [areas]
            if not isinstance(areas, list):
                continue
            for area in areas:
                code = area.get("aac") if isinstance(area, dict) else None
                if isinstance(code, str):
                    code = code.strip()
                    if code and code not in area_codes:
                        area_codes.append(code)

        precis_area = hierarchy.get("precis_fcst")
        precis_code = precis_area.get("aac") if isinstance(precis_area, dict) else None
        if isinstance(precis_code, str):
            precis_code = precis_code.strip() or None
        else:
            precis_code = None
        return area_codes, precis_code

    async def _request_observations(
        self, nearest: dict[str, Any], nearby: Any
    ) -> dict[str, Any]:
        station_id = str(nearest["id"])
        try:
            observation = await self.client.latest_observations(station_id)
        except BoMApiError as err:
            if err.status != 404:
                raise
            _LOGGER.debug("BoM observations for station %s returned 404", station_id)
        else:
            if _eligible_observations(observation):
                return {"observation": observation, "station": nearest}
            _LOGGER.debug(
                "BoM observations for station %s are unusable or stale", station_id
            )

        candidates: dict[str, dict[str, Any]] = {}
        if isinstance(nearby, list):
            nearest_id = _station_id(station_id)
            for candidate in nearby:
                if not isinstance(candidate, dict):
                    continue
                candidate_id = _station_id(candidate.get("id"))
                if candidate_id is not None and candidate_id != nearest_id:
                    candidates.setdefault(candidate_id, candidate)
        if not candidates:
            _LOGGER.error("BoM place %s has no alternative stations", self.place_id)
            return {}

        batch = await self.client.latest_observations_list(
            [str(candidate["id"]).strip() for candidate in candidates.values()]
        )
        rows = batch.get("obs_list") if isinstance(batch, dict) else None
        if not isinstance(rows, list):
            _LOGGER.error("BoM nearby observations response is malformed")
            return {}

        observations = {}
        for row in rows:
            if not _eligible_observations(row):
                continue
            station = row.get("stn") or {}
            identity = station.get("identity") or {}
            candidate_id = _station_id(identity.get("bom_stn_num"))
            if candidate_id in candidates:
                observations.setdefault(candidate_id, row)
        for candidate_id, candidate in candidates.items():
            if candidate_id in observations:
                _LOGGER.info(
                    "Using BoM station %s instead of station %s",
                    candidate["id"],
                    station_id,
                )
                return {"observation": observations[candidate_id], "station": candidate}

        _LOGGER.error("No nearby station has usable current BoM observations")
        return {}

    async def _request_forecasts(
        self, place: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        grid = (place.get("gridcells") or {}).get("forecast") or {}
        grid_x = grid.get("x")
        grid_y = grid.get("y")
        timezone = place.get("timezone")
        if grid_x is None or grid_y is None or not timezone:
            _LOGGER.error(
                "BoM place %s has no forecast grid or timezone", self.place_id
            )
            return None, None, False

        area_codes, precis_code = self._area_codes(place)
        requests: dict[str, Callable[[], Awaitable[dict[str, Any]]]] = {
            "daily_forecasts": lambda: self.client.daily_forecasts(
                grid_x, grid_y, timezone
            ),
            "hourly_forecasts": lambda: self.client.hourly_forecasts(
                grid_x, grid_y, timezone
            ),
            "three_hourly_forecasts": lambda: self.client.three_hourly_forecasts(
                grid_x, grid_y, timezone
            ),
            "astronomical_forecasts": lambda: self.client.astronomical_forecasts(
                self.longitude, self.latitude
            ),
        }
        if area_codes:
            requests["forecast_texts"] = lambda: self.client.forecast_texts(
                area_codes, timezone
            )
        if precis_code and precis_code not in area_codes:
            requests["precis_forecast_texts"] = lambda: self.client.forecast_texts(
                precis_code, timezone
            )

        validators = {
            "daily_forecasts": _valid_daily,
            "hourly_forecasts": _valid_hourly,
            "three_hourly_forecasts": _valid_three_hourly,
            "astronomical_forecasts": _valid_optional_daily,
            "forecast_texts": _valid_optional_daily,
            "precis_forecast_texts": _valid_optional_daily,
        }
        results = await asyncio.gather(
            *(
                self._fetch(key, request, validators.get(key))
                for key, request in requests.items()
            )
        )
        results_by_key = dict(zip(requests, results, strict=True))
        success = all(
            results_by_key[key][1] for key in ("daily_forecasts", "hourly_forecasts")
        )
        if not success:
            return None, None, False
        payloads = {
            key: data if ok else None
            for key, (data, ok, _invalid) in results_by_key.items()
        }
        mapped = NewApiPayloadMapper.forecasts_to_legacy(
            payloads.get("daily_forecasts"),
            payloads.get("hourly_forecasts"),
            payloads.get("three_hourly_forecasts"),
            payloads.get("astronomical_forecasts"),
            payloads.get("forecast_texts"),
            payloads.get("precis_forecast_texts"),
        )
        return (
            mapped["daily_forecasts_data"] or {"metadata": {}, "data": []},
            mapped["hourly_forecasts_data"] or {"metadata": {}, "data": []},
            success,
        )

    @staticmethod
    def _flatten_observations(data: dict[str, Any]) -> None:
        wind = data.pop("wind", None)
        gust = data.pop("gust", None)
        data["wind_direction"] = (wind or {}).get("direction")
        data["wind_speed_kilometre"] = (wind or {}).get("speed_kilometre")
        data["wind_speed_knot"] = (wind or {}).get("speed_knot")
        data["gust_speed_kilometre"] = (gust or {}).get("speed_kilometre")
        data["gust_speed_knot"] = (gust or {}).get("speed_knot")

    def _coordinator_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        observation = (self.observations_data or {}).get("data") or {}
        data.update(observation)
        first_day = (self.daily_forecasts_data or {}).get("data") or []
        if first_day:
            data.update(first_day[0])
        data["warnings"] = len(self.warnings_data["data"])
        return data

    async def async_update(self) -> dict[str, Any]:
        """Refresh all API data while retaining cached values after failures."""
        now = time.monotonic()
        if self._last_update and now - self._last_update < MIN_UPDATE_INTERVAL:
            return self._coordinator_data()
        self._last_update = now
        self.last_update_success = True
        if self.place_details is None:
            details, success, _invalid = await self._fetch(
                "place_details", lambda: self.client.place_details(self.place_id)
            )
            if not success or details is None:
                self.last_update_success = False
                return self._coordinator_data()
            self.place_details = details
            self.locations_data = NewApiPayloadMapper.place_to_location(details)

        place = self.place_details.get("place", {})
        hierarchy = place.get("location_hierarchy") or {}
        nearest = hierarchy.get("nearest") or {}
        station_id = nearest.get("id")
        if _station_id(station_id) is None:
            self.last_update_success = False
            _LOGGER.error(
                "BoM place %s has no nearby observation station", self.place_id
            )
            return self._coordinator_data()

        observations_result, warnings_result, forecasts_result = await asyncio.gather(
            self._fetch(
                f"observations_{station_id}",
                lambda: self._request_observations(nearest, hierarchy.get("nearby")),
                lambda data: (
                    isinstance(data, dict)
                    and isinstance(data.get("observation"), dict)
                    and isinstance(data.get("station"), dict)
                ),
            ),
            self._fetch(
                "warnings",
                lambda: self.client.warnings(self.longitude, self.latitude),
                _valid_warnings,
            ),
            self._request_forecasts(place),
        )

        selected_observation, observations_ok, _ = observations_result
        warnings_payload, warnings_ok, warnings_invalid = warnings_result
        self.warnings_update_success = warnings_ok
        daily_forecasts, hourly_forecasts, forecasts_ok = forecasts_result
        if daily_forecasts is not None:
            self.daily_forecasts_data = daily_forecasts
        if hourly_forecasts is not None:
            self.hourly_forecasts_data = hourly_forecasts

        if selected_observation is not None and observations_ok:
            self.observations_data = NewApiPayloadMapper.observations_to_legacy(
                self.place_details,
                selected_observation["observation"],
                selected_station=selected_observation["station"],
            )
            self._flatten_observations(self.observations_data["data"])
        if warnings_payload is not None and warnings_ok:
            self.warnings_data = NewApiPayloadMapper.warnings_to_legacy(
                warnings_payload
            )

        self.last_update_success = (
            observations_ok and (warnings_ok or warnings_invalid) and forecasts_ok
        )
        return self._coordinator_data()
