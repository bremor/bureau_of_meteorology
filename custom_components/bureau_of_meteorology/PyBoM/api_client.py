"""BoM HTTP client and backwards-compatible payload mapper facade."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from urllib.parse import quote

import aiohttp

from . import forecast_mapper, mapping_utils, observation_mapper, warning_details_api
from .api_common import API_BASE as API_BASE
from .api_common import DEFAULT_HEADERS as DEFAULT_HEADERS
from .api_common import BoMApiError as BoMApiError
from .forecast_mapper import FIRE_DANGER_COLOURS as FIRE_DANGER_COLOURS
from .mapping_utils import parse_utc_timestamp as _parse_utc_timestamp  # noqa: F401
from .warning_mapper import map_warning_list

PLACE_AUTOCOMPLETE_URL = f"{API_BASE}/locations/places/autocomplete"
PLACE_SEARCH_URL = f"{API_BASE}/locations/places/search"
PLACE_DETAILS_URL = f"{API_BASE}/locations/places/details/place"
PLACE_AUTOCOMPLETE_FILTER = (
    "nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB,"
    "match_coastal_status:true"
)
# BoM's website filter also matches elevation and coastal status, which can drop
# the closest stations. The manual station picker offers these as well.
PICKER_STATION_FILTER = "nearby_type:bom_stn,capability:SENSOR_TEMPERATURE_DB"
# observations/latest-list returns HTTP 422 for more station ids than this.
LATEST_LIST_MAX_STATIONS = 10


class NewApiClient:
    """Make requests to BoM's newer place/grid/station API.

    The caller owns the aiohttp session. The active collector and config flows
    share this client for data refreshes and place selection.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    async def _get_json(self, url: str, *, params=None, headers=None):
        request_headers = {**DEFAULT_HEADERS, **(headers or {})}
        async with self._session.get(
            url, params=params, headers=request_headers
        ) as response:
            if response.status != 200:
                raise BoMApiError(response.status, url)
            return await response.json()

    async def autocomplete_places(self, name: str, limit: int = 5):
        """Find candidate places by name."""
        return await self._get_json(
            PLACE_AUTOCOMPLETE_URL,
            params={
                "name": name,
                "limit": str(limit),
                "website-sort": "true",
                "include-states": "true",
                "include-districts": "true",
            },
            headers={
                "Origin": "https://www.bom.gov.au",
                "Referer": "https://www.bom.gov.au/",
            },
        )

    async def search_coordinates(self, latitude: float, longitude: float):
        """Resolve coordinates using BoM's location search."""
        return await self._get_json(
            PLACE_SEARCH_URL,
            params={
                "coordinate": f'"{longitude:.3f},{latitude:.3f}"',
                "filter": "type:place,nearby_type:bom_stn",
                "radius": "100000",
                "website-sort": "true",
            },
        )

    async def place_details(
        self,
        place_id: str,
        *,
        filter: str = PLACE_AUTOCOMPLETE_FILTER,
        radius: int = 100000,
        nearby_limit: int = 10,
    ):
        """Fetch canonical place details and nearby stations."""
        url = f"{PLACE_DETAILS_URL}/{quote(place_id, safe='')}"
        return await self._get_json(
            url,
            params={
                "filter": filter,
                "radius": str(radius),
                "nearby_limit": str(nearby_limit),
            },
        )

    async def daily_forecasts(self, x: int, y: int, timezone: str):
        """Fetch daily forecasts for a forecast grid cell."""
        return await self._get_json(
            f"{API_BASE}/forecasts/daily/{x}/{y}", params={"timezone": timezone}
        )

    async def hourly_forecasts(self, x: int, y: int, timezone: str):
        """Fetch one-hour forecasts for a forecast grid cell."""
        return await self._get_json(
            f"{API_BASE}/forecasts/1hourly/{x}/{y}", params={"timezone": timezone}
        )

    async def three_hourly_forecasts(self, x: int, y: int, timezone: str):
        """Fetch three-hour forecasts for a forecast grid cell."""
        return await self._get_json(
            f"{API_BASE}/forecasts/3hourly/{x}/{y}", params={"timezone": timezone}
        )

    async def astronomical_forecasts(self, longitude: float, latitude: float):
        """Fetch astronomical forecast data for coordinates."""
        return await self._get_json(
            f"{API_BASE}/forecasts/astro/{longitude}/{latitude}"
        )

    async def forecast_texts(self, aac: str | Sequence[str], timezone: str):
        """Fetch forecast text for one or more area codes."""
        if not aac:
            raise ValueError("At least one forecast area code is required")
        if isinstance(aac, str):
            params = {"aac": aac, "timezone": timezone}
        else:
            params = [("aac", code) for code in aac] + [("timezone", timezone)]
        return await self._get_json(f"{API_BASE}/forecasts/texts", params=params)

    async def tidal_forecasts(self, aac: str):
        """Fetch tide predictions for a tidal location area code."""
        return await self._get_json(f"{API_BASE}/forecasts/tidal/{quote(aac, safe='')}")

    async def latest_observations(self, station_id: str):
        """Fetch latest surface-air observations for a station."""
        return await self._get_json(
            f"{API_BASE}/observations/latest/{quote(str(station_id), safe='')}"
            "/atm/surf_air",
            params={"include_qc_results": "false"},
        )

    async def recent_observations(
        self, station_id: str, from_time_utc: str, to_time_utc: str, duration: str
    ):
        """Fetch recent surface-air observations for a station and time range."""
        return await self._get_json(
            f"{API_BASE}/observations/recent/{quote(str(station_id), safe='')}"
            "/atm/surf_air",
            params={
                "from_time_utc": from_time_utc,
                "to_time_utc": to_time_utc,
                "duration": duration,
                "include_qc_results": "false",
            },
        )

    async def observation_extremes(self, station_id: str):
        """Fetch latest observed extremes for a station."""
        return await self._get_json(
            f"{API_BASE}/observations/extremes/latest/atm/surf_air",
            params={"bom_stn_num": str(station_id)},
        )

    async def latest_observations_list(self, station_ids: Sequence[str]):
        """Fetch latest surface-air observations for multiple stations.

        BoM rejects requests for more than ``LATEST_LIST_MAX_STATIONS`` stations
        with HTTP 422, so larger lists are fetched in batches and their
        ``obs_list`` rows combined in request order.
        """
        if not station_ids or isinstance(station_ids, str):
            raise ValueError("A non-empty sequence of station IDs is required")
        station_ids = [str(station_id) for station_id in station_ids]
        payloads = []
        for start in range(0, len(station_ids), LATEST_LIST_MAX_STATIONS):
            params = [
                ("bom_stn_num", station_id)
                for station_id in station_ids[start : start + LATEST_LIST_MAX_STATIONS]
            ]
            params.append(("include_qc_results", "false"))
            payloads.append(
                await self._get_json(
                    f"{API_BASE}/observations/latest-list/atm/surf_air", params=params
                )
            )
        if len(payloads) == 1:
            return payloads[0]
        rows = []
        for payload in payloads:
            batch_rows = payload.get("obs_list") if isinstance(payload, dict) else None
            if not isinstance(batch_rows, list):
                # Hand the malformed batch to the caller's own validation.
                return payload
            rows.extend(batch_rows)
        return {**payloads[0], "obs_list": rows}

    async def warning_details(self, product_id: str) -> dict:
        """Delegate optional details transport using the caller-owned session."""
        return await warning_details_api.fetch_warning_details(
            self._session, product_id
        )

    async def warning_image(self, url: str) -> bytes:
        """Retrieve a validated BoM warning graphic through the shared session."""
        return await warning_details_api.fetch_warning_image(self._session, url)

    async def warnings(self, longitude: float, latitude: float):
        """Fetch warnings with coordinates truncated toward zero to two decimals."""
        lon = Decimal(str(longitude)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        lat = Decimal(str(latitude)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        return await self._get_json(
            f"{API_BASE}/warnings/list",
            params={
                "area_type": "coordinate",
                "area_code": f"{lon},{lat}",
            },
        )


class NewApiPayloadMapper:
    """Compatibility facade for the existing collector and mapper callers."""

    COMPASS_DIRECTIONS = mapping_utils.COMPASS_DIRECTIONS
    _timestamp = staticmethod(mapping_utils.response_timestamp)
    _optional_measurement = staticmethod(observation_mapper._optional_measurement)
    _round_observation_temperature = staticmethod(
        observation_mapper._round_observation_temperature
    )
    _round_forecast_temperature = staticmethod(
        forecast_mapper._round_forecast_temperature
    )
    _uv_category_from_index = staticmethod(forecast_mapper._uv_category_from_index)
    _rain_range_from_precip = staticmethod(forecast_mapper._rain_range_from_precip)
    _pick_text_detail = staticmethod(forecast_mapper._pick_text_detail)
    _index_text_by_date = staticmethod(forecast_mapper._index_text_by_date)
    _fire_danger_category = staticmethod(forecast_mapper._fire_danger_category)
    _pick_precis_text = staticmethod(forecast_mapper._pick_precis_text)
    _fill_day_zero_icon = staticmethod(forecast_mapper._fill_day_zero_icon)
    _daily_forecasts_to_legacy = staticmethod(
        forecast_mapper._daily_forecasts_to_legacy
    )
    _fill_now_block = staticmethod(forecast_mapper._fill_now_block)
    _hourly_forecasts_to_legacy = staticmethod(
        forecast_mapper._hourly_forecasts_to_legacy
    )
    _speed_mps_to_kmh = staticmethod(mapping_utils.speed_mps_to_kmh)
    _speed_mps_to_knots = staticmethod(mapping_utils.speed_mps_to_knots)
    _wind_direction_from_degrees = staticmethod(
        mapping_utils.wind_direction_from_degrees
    )

    @classmethod
    def place_to_location(cls, place_details):
        """Convert canonical place details to the legacy location structure."""
        place = place_details["place"]
        coordinate = place.get("coordinate", {})
        state = place.get("state", {})
        return {
            "metadata": {"response_timestamp": cls._timestamp()},
            "data": {
                "id": place.get("id"),
                "name": place.get("name"),
                "state": state.get("abbrev") if isinstance(state, dict) else state,
                "timezone": place.get("timezone"),
                "latitude": coordinate.get("latitude"),
                "longitude": coordinate.get("longitude"),
            },
        }

    @classmethod
    def observations_to_legacy(
        cls, place_details, observation_payload, *, selected_station=None
    ):
        """Convert station observations using the existing response clock."""
        return observation_mapper.map_observations(
            place_details,
            observation_payload,
            selected_station=selected_station,
            timestamp=cls._timestamp,
        )

    @classmethod
    def warnings_to_legacy(cls, warnings_payload):
        """Convert coordinate warnings to the legacy warnings structure."""
        return map_warning_list(warnings_payload, timestamp=cls._timestamp)

    @classmethod
    def forecasts_to_legacy(
        cls,
        daily_payload,
        hourly_payload,
        three_hourly_payload,
        astro_payload,
        text_payload,
        precis_text_payload=None,
        *,
        now=None,
        forecast_timezone=None,
    ):
        """Convert forecast payloads while preserving the facade clock seam."""
        return forecast_mapper.map_forecasts(
            daily_payload,
            hourly_payload,
            three_hourly_payload,
            astro_payload,
            text_payload,
            precis_text_payload,
            now=datetime.now(UTC) if now is None else now,
            forecast_timezone=forecast_timezone,
        )
