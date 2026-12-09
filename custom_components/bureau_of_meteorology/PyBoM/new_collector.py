"""Collect and adapt data from BoM's place/grid/station API."""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .api_client import BoMApiError, NewApiClient, NewApiPayloadMapper

_LOGGER = logging.getLogger(__name__)

MAX_RETRIES = 3
RETRY_DELAY_BASE = 2
MIN_UPDATE_INTERVAL = 5 * 60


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
        self._cache: dict[str, dict[str, Any]] = {}
        self._last_update = 0.0

    async def _fetch(
        self,
        key: str,
        request: Callable[[], Awaitable[dict[str, Any]]],
    ) -> tuple[dict[str, Any] | None, bool]:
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
                    (copy.deepcopy(cached["data"]), False)
                    if cached is not None
                    else (None, False)
                )

            self._cache[key] = {"data": copy.deepcopy(data), "timestamp": time.time()}
            return data, True

        return None, False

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

        results = await asyncio.gather(
            *(self._fetch(key, request) for key, request in requests.items())
        )
        payloads = {
            key: data for key, (data, _success) in zip(requests, results, strict=True)
        }
        success = all(ok for _data, ok in results)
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
        self._flatten_observations(data)
        first_day = (self.daily_forecasts_data or {}).get("data") or []
        if first_day:
            data.update(first_day[0])
        return data

    async def async_update(self) -> dict[str, Any]:
        """Refresh all API data while retaining cached values after failures."""
        now = time.monotonic()
        if self._last_update and now - self._last_update < MIN_UPDATE_INTERVAL:
            return self._coordinator_data()
        self._last_update = now
        self.last_update_success = True
        if self.place_details is None:
            details, success = await self._fetch(
                "place_details", lambda: self.client.place_details(self.place_id)
            )
            if not success or details is None:
                self.last_update_success = False
                return self._coordinator_data()
            self.place_details = details
            self.locations_data = NewApiPayloadMapper.place_to_location(details)

        place = self.place_details.get("place", {})
        nearest = (place.get("location_hierarchy") or {}).get("nearest") or {}
        station_id = nearest.get("id")
        if not station_id:
            self.last_update_success = False
            _LOGGER.error(
                "BoM place %s has no nearby observation station", self.place_id
            )
            return self._coordinator_data()

        observations_result, warnings_result, forecasts_result = await asyncio.gather(
            self._fetch(
                f"observations_{station_id}",
                lambda: self.client.latest_observations(str(station_id)),
            ),
            self._fetch(
                "warnings",
                lambda: self.client.warnings(self.longitude, self.latitude),
            ),
            self._request_forecasts(place),
        )

        observation_payload, observations_ok = observations_result
        warnings_payload, warnings_ok = warnings_result
        daily_forecasts, hourly_forecasts, forecasts_ok = forecasts_result
        if daily_forecasts is not None:
            self.daily_forecasts_data = daily_forecasts
        if hourly_forecasts is not None:
            self.hourly_forecasts_data = hourly_forecasts

        if observation_payload is not None:
            self.observations_data = NewApiPayloadMapper.observations_to_legacy(
                self.place_details, observation_payload
            )
            self._flatten_observations(self.observations_data["data"])
        if warnings_payload is not None:
            self.warnings_data = NewApiPayloadMapper.warnings_to_legacy(
                warnings_payload
            )

        self.last_update_success = observations_ok and warnings_ok and forecasts_ok
        return self._coordinator_data()
