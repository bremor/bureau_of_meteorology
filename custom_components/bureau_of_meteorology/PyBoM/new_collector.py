"""Collect and adapt data from BoM's place/grid/station API."""

from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .api_client import BoMApiError, NewApiClient, NewApiPayloadMapper
from .observation_stations import (
    eligible_observations,
    normalize_station_id,
    observation_rejection,
    observation_stations,
)
from .payload_validation import (
    valid_daily,
    valid_hourly,
    valid_optional_daily,
    valid_place_details,
    valid_three_hourly,
)
from .places import forecast_location as validate_forecast_location
from .warning_enrichment import WarningEnrichment
from .warning_mapper import valid_warning_list

_LOGGER = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_DELAY_BASE = 2
MIN_UPDATE_INTERVAL = 5 * 60
MAX_OPTIONAL_CACHE_AGE = 60 * 60
_TEXT_WEATHER_FIELDS = (
    "precis_text",
    "locality_text",
    "metropolitan_text",
    "public_district_text",
    "coast_text",
    "region_text",
)


def _is_retryable_error(err: Exception) -> bool:
    """Return whether a request error should be retried."""
    if isinstance(err, BoMApiError):
        return err.status in (408, 429) or err.status >= 500
    return isinstance(err, (aiohttp.ClientError, TimeoutError))


class NewApiCollector:
    """Fetch BoM data for a selected canonical place."""

    def __init__(
        self,
        client: NewApiClient,
        place_id: str,
        latitude: float,
        longitude: float,
        *,
        station_id: str = "auto",
        automatic_station_id: str = "auto",
        forecast_location: dict[str, Any] | None = None,
        warning_enrichment_enabled: bool = False,
        warning_image_cache=None,
    ) -> None:
        self.client = client
        self.place_id = place_id
        self.latitude = latitude
        self.longitude = longitude
        self.station_id = station_id
        self.automatic_station_id = automatic_station_id
        self.forecast_location = (
            validate_forecast_location(forecast_location)
            if forecast_location is not None
            else None
        )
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
        self._warning_enrichment = (
            WarningEnrichment(
                client.warning_details, enabled=True, image_cache=warning_image_cache
            )
            if warning_enrichment_enabled
            else None
        )
        self._cache: dict[str, dict[str, Any]] = {}
        self._text_field_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self._last_update = 0.0
        self._missing_station: str | None = None

    async def _fetch(
        self,
        key: str,
        request: Callable[[], Awaitable[dict[str, Any]]],
        validator: Callable[[Any], bool] | None = None,
        *,
        invalid_message: str = "response is malformed or incomplete",
        retry: bool = True,
    ) -> tuple[dict[str, Any] | None, bool, bool]:
        max_attempts = MAX_RETRIES if retry else 1
        for attempt in range(max_attempts):
            try:
                data = await request()
            except (aiohttp.ClientError, TimeoutError, BoMApiError) as err:
                if retry and _is_retryable_error(err) and attempt < MAX_RETRIES - 1:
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
                _LOGGER.error("BoM %s %s", key, invalid_message)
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
        self, primary: dict[str, Any], nearby: Any
    ) -> dict[str, Any]:
        station_id = str(primary["id"])
        for attempt in range(MAX_RETRIES):
            try:
                observation = await self.client.latest_observations(station_id)
            except (aiohttp.ClientError, TimeoutError, BoMApiError) as err:
                if isinstance(err, BoMApiError) and err.status == 404:
                    # Warn once per missing station; repeats every poll are noise.
                    _LOGGER.log(
                        logging.DEBUG
                        if self._missing_station == station_id
                        else logging.WARNING,
                        "BoM observations for station %s returned 404",
                        station_id,
                    )
                    self._missing_station = station_id
                    break
                if _is_retryable_error(err) and attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAY_BASE**attempt
                    _LOGGER.warning(
                        "BoM observations_%s request failed (%s/%s): %s; retrying in %s seconds",
                        station_id,
                        attempt + 1,
                        MAX_RETRIES,
                        err,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                raise
            else:
                # The station answered, so its next 404 starts a new outage.
                self._missing_station = None
                reason, age = observation_rejection(observation, now=time.time())
                if reason is None:
                    return {"observation": observation, "station": primary}
                age_description = f"{age:.1f} seconds" if age is not None else "unknown"
                if attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAY_BASE**attempt
                    _LOGGER.warning(
                        "BoM observations for station %s rejected: %s "
                        "(age: %s; attempt %s/%s); retrying in %s seconds",
                        station_id,
                        reason,
                        age_description,
                        attempt + 1,
                        MAX_RETRIES,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                _LOGGER.warning(
                    "BoM observations for station %s rejected: %s "
                    "(age: %s; after %s attempts)",
                    station_id,
                    reason,
                    age_description,
                    MAX_RETRIES,
                )

        candidates: dict[str, dict[str, Any]] = {}
        invalid_candidates = 0
        primary_candidates = 0
        if isinstance(nearby, list):
            primary_id = normalize_station_id(station_id)
            for candidate in nearby:
                if not isinstance(candidate, dict):
                    invalid_candidates += 1
                    continue
                candidate_id = normalize_station_id(candidate.get("id"))
                if candidate_id is None:
                    invalid_candidates += 1
                elif candidate_id == primary_id:
                    primary_candidates += 1
                else:
                    candidates.setdefault(candidate_id, candidate)
        if not candidates:
            if nearby is None:
                candidate_details = "candidate list missing"
            elif not isinstance(nearby, list):
                candidate_details = "candidate list is not a list"
            else:
                candidate_details = (
                    f"{len(nearby)} entries, {invalid_candidates} invalid, "
                    f"{primary_candidates} matching the primary station"
                )
            _LOGGER.error(
                "BoM place %s has no alternative stations (%s)",
                self.place_id,
                candidate_details,
            )
            return {}

        station_ids = [
            str(candidate["id"]).strip() for candidate in candidates.values()
        ]
        batch = None
        for attempt in range(MAX_RETRIES):
            try:
                batch = await self.client.latest_observations_list(station_ids)
                break
            except (aiohttp.ClientError, TimeoutError, BoMApiError) as err:
                if _is_retryable_error(err) and attempt < MAX_RETRIES - 1:
                    delay = RETRY_DELAY_BASE**attempt
                    _LOGGER.warning(
                        "BoM nearby observations request failed (%s/%s): %s; retrying in %s seconds",
                        attempt + 1,
                        MAX_RETRIES,
                        err,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                raise
        rows = batch.get("obs_list") if isinstance(batch, dict) else None
        if not isinstance(rows, list):
            _LOGGER.error("BoM nearby observations response is malformed")
            return {}

        observations = {}
        for row in rows:
            if not eligible_observations(row, now=time.time()):
                continue
            station = row.get("stn") or {}
            identity = station.get("identity") or {}
            candidate_id = normalize_station_id(identity.get("bom_stn_num"))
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

    @staticmethod
    def _is_optional_cache_fresh(cached: dict[str, Any] | None, now: float) -> bool:
        if cached is None:
            return False
        fetched = cached.get("timestamp")
        return (
            isinstance(fetched, (int, float))
            and not isinstance(fetched, bool)
            and math.isfinite(fetched)
            and 0 <= now - fetched <= MAX_OPTIONAL_CACHE_AGE
        )

    def _apply_cached_text_fields(
        self, payload: dict[str, Any], now: float, *, record_fresh: bool
    ) -> dict[str, Any]:
        """Record fresh weather text fields and fill omitted fields within TTL."""
        daily = (payload.get("fcst") or {}).get("daily")
        if not isinstance(daily, list) or not daily:
            return payload
        self._text_field_cache = {
            k: v
            for k, v in self._text_field_cache.items()
            if 0 <= now - v["timestamp"] <= MAX_OPTIONAL_CACHE_AGE
        }
        by_date = NewApiPayloadMapper._index_text_by_date(daily)
        merged_daily = []
        for date_value, item in by_date.items():
            item_copy = copy.deepcopy(item)
            weather = (
                item_copy.setdefault("atm", {})
                .setdefault("surf_air", {})
                .setdefault("weather", {})
            )
            for field in _TEXT_WEATHER_FIELDS:
                value = weather.get(field)
                if isinstance(value, str) and value:
                    if record_fresh:
                        self._text_field_cache[(date_value, field)] = {
                            "value": value,
                            "timestamp": now,
                        }
                else:
                    cached = self._text_field_cache.get((date_value, field))
                    if cached is not None:
                        weather[field] = cached["value"]
            merged_daily.append(item_copy)
        merged = copy.deepcopy(payload)
        merged["fcst"]["daily"] = merged_daily
        return merged

    async def _request_forecasts(
        self, place: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        location = self.forecast_location or place
        grid = (location.get("gridcells") or {}).get("forecast") or {}
        grid_x = grid.get("x")
        grid_y = grid.get("y")
        timezone = location.get("timezone")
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
            "daily_forecasts": valid_daily,
            "hourly_forecasts": valid_hourly,
            "three_hourly_forecasts": valid_three_hourly,
            "astronomical_forecasts": valid_optional_daily,
            "forecast_texts": valid_optional_daily,
            "precis_forecast_texts": valid_optional_daily,
        }
        prev_cache = {
            key: copy.deepcopy(self._cache[key])
            for key in requests
            if key in self._cache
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
            for key in requests:
                if key in prev_cache:
                    self._cache[key] = prev_cache[key]
                else:
                    self._cache.pop(key, None)
            return None, None, False
        now = time.time()
        payloads: dict[str, dict[str, Any] | None] = {}
        for key, (data, ok, _invalid) in results_by_key.items():
            if ok:
                if (
                    key
                    in (
                        "astronomical_forecasts",
                        "forecast_texts",
                        "precis_forecast_texts",
                    )
                    and not ((data or {}).get("fcst") or {}).get("daily")
                    and self._is_optional_cache_fresh(prev_cache.get(key), now)
                ):
                    self._cache[key] = prev_cache[key]
                    data = copy.deepcopy(prev_cache[key]["data"])
                    ok = False
                if (
                    key in ("forecast_texts", "precis_forecast_texts")
                    and data is not None
                ):
                    data = self._apply_cached_text_fields(data, now, record_fresh=ok)
                payloads[key] = data
            elif self._is_optional_cache_fresh(prev_cache.get(key), now):
                if (
                    key in ("forecast_texts", "precis_forecast_texts")
                    and data is not None
                ):
                    data = self._apply_cached_text_fields(data, now, record_fresh=False)
                payloads[key] = data
            else:
                payloads[key] = None
        mapped = NewApiPayloadMapper.forecasts_to_legacy(
            payloads.get("daily_forecasts"),
            payloads.get("hourly_forecasts"),
            payloads.get("three_hourly_forecasts"),
            payloads.get("astronomical_forecasts"),
            payloads.get("forecast_texts"),
            payloads.get("precis_forecast_texts"),
            forecast_timezone=timezone,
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
                "place_details",
                lambda: self.client.place_details(self.place_id),
                valid_place_details,
            )
            if not success or details is None:
                self.last_update_success = False
                return self._coordinator_data()
            self.place_details = details
            self.locations_data = NewApiPayloadMapper.place_to_location(details)
            if self.forecast_location is not None:
                self.locations_data["data"].update(
                    timezone=self.forecast_location["timezone"],
                    latitude=self.latitude,
                    longitude=self.longitude,
                )

        place = self.place_details.get("place", {})
        hierarchy = place.get("location_hierarchy") or {}
        nearest = hierarchy.get("nearest") or {}
        primary = nearest
        nearby = hierarchy.get("nearby")
        preferred_station = self.station_id
        preferred_id = normalize_station_id(preferred_station)
        if preferred_id is None:
            preferred_station = self.automatic_station_id
            preferred_id = normalize_station_id(preferred_station)
        if preferred_id is not None:
            candidates = observation_stations(place)
            # A saved station may be absent from a later place response. Keep
            # trying it, with the current nearest-first candidates as fallback.
            primary = candidates.get(
                preferred_id, {"id": str(preferred_station).strip()}
            )
            nearby = list(candidates.values())

        station_id = primary.get("id")
        if normalize_station_id(station_id) is None:
            self.last_update_success = False
            _LOGGER.error(
                "BoM place %s has no nearby observation station", self.place_id
            )
            return self._coordinator_data()

        observations_result, warnings_result, forecasts_result = await asyncio.gather(
            self._fetch(
                f"observations_{station_id}",
                lambda: self._request_observations(primary, nearby),
                lambda data: (
                    isinstance(data, dict)
                    and isinstance(data.get("observation"), dict)
                    and isinstance(data.get("station"), dict)
                ),
                invalid_message="no usable observation was selected",
                retry=False,
            ),
            self._fetch(
                "warnings",
                lambda: self.client.warnings(self.longitude, self.latitude),
                valid_warning_list,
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
            if self._warning_enrichment is not None:
                try:
                    self.warnings_data = await self._warning_enrichment.enrich(
                        self.warnings_data, fresh=True
                    )
                except Exception as err:  # noqa: BLE001
                    # Keep the authoritative base list even if optional work fails.
                    # CancelledError is not an Exception and still propagates.
                    for warning in self.warnings_data["data"]:
                        warning["enrichment_status"] = "unavailable"
                    _LOGGER.warning("Warning enrichment failed: %s", type(err).__name__)

        self.last_update_success = (
            observations_ok and (warnings_ok or warnings_invalid) and forecasts_ok
        )
        return self._coordinator_data()
