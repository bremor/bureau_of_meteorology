"""Client and payload adapters for BoM's newer place/grid/station API."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from .const import ICON_CODE_MAP, MAP_MDI_ICON
from .warning_mapper import map_warning_list

API_BASE = "https://api.bom.gov.au/apikey/v1"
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
DEFAULT_HEADERS = {"User-Agent": "MakeThisAPIOpenSource/1.0.0"}
_LOGGER = logging.getLogger(__name__)

FIRE_DANGER_COLOURS = {
    "moderate": "#64bf30",
    "high": "#fedd3a",
}


def _parse_utc_timestamp(value):
    """Parse an offset-aware timestamp for comparison as a UTC instant."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _daily_forecast_timezone(
    forecast_timezone, daily_payload, hourly_payload, astro_payload
):
    """Resolve the timezone used to identify a local daily forecast."""
    forecast_timezones = [
        timezone
        for payload in (daily_payload, hourly_payload)
        if (timezone := ((payload or {}).get("meta") or {}).get("local_timezone"))
    ]
    astronomy_timezone = ((astro_payload or {}).get("meta") or {}).get("local_timezone")
    timezone_name = (
        forecast_timezone
        if forecast_timezone is not None
        else forecast_timezones[0]
        if forecast_timezones
        else astronomy_timezone
    )
    if timezone_name is None:
        return None, True
    if any(timezone != timezone_name for timezone in forecast_timezones):
        _LOGGER.warning("Daily forecast timezones do not match; night icon is unknown")
        return None, False
    if not isinstance(timezone_name, str):
        _LOGGER.warning("Invalid daily forecast timezone %r", timezone_name)
        return None, False
    try:
        return ZoneInfo(timezone_name), True
    except (ValueError, ZoneInfoNotFoundError):
        _LOGGER.warning("Invalid daily forecast timezone %r", timezone_name)
        return None, False


def _index_astronomy_by_local_date(astro_items, local_timezone):
    """Index complete astronomical data by local date."""
    astronomy = {}
    for item in astro_items:
        date_value = item.get("date_utc")
        day_start = _parse_utc_timestamp(date_value)
        if day_start is not None:
            local_date = day_start.astimezone(local_timezone).date()
        else:
            try:
                local_date = date.fromisoformat(date_value)
            except (TypeError, ValueError):
                _LOGGER.warning("Invalid astronomical forecast date %r", date_value)
                continue
        if local_date in astronomy:
            _LOGGER.warning(
                "Duplicate astronomical forecast for local date %s", local_date
            )
            astronomy[local_date] = None
            continue
        astro = item.get("astro") or {}
        sunrise = _parse_utc_timestamp(astro.get("sunrise_utc"))
        sunset = _parse_utc_timestamp(astro.get("sunset_utc"))
        if (
            sunrise is None
            or sunset is None
            or sunrise >= sunset
            or sunrise.astimezone(local_timezone).date() != local_date
            or sunset.astimezone(local_timezone).date() != local_date
        ):
            _LOGGER.warning(
                "Incomplete or invalid astronomy for local date %s", local_date
            )
            astronomy[local_date] = None
        else:
            astronomy[local_date] = (sunrise, sunset)
    return astronomy


def _astronomy_by_local_date(hourly_payload, astro_payload, astro_items):
    """Resolve the timezone and index hourly astronomical data."""
    hourly_timezone = (hourly_payload.get("meta") or {}).get("local_timezone")
    astro_timezone = ((astro_payload or {}).get("meta") or {}).get("local_timezone")
    timezone_name = hourly_timezone or astro_timezone
    if not isinstance(timezone_name, str) or not timezone_name:
        _LOGGER.warning("Forecast timezone is missing; hourly day/night is unknown")
        return None, {}
    try:
        local_timezone = ZoneInfo(timezone_name)
    except (ValueError, ZoneInfoNotFoundError):
        _LOGGER.warning(
            "Invalid forecast timezone %r; hourly day/night is unknown", timezone_name
        )
        return None, {}

    return local_timezone, _index_astronomy_by_local_date(astro_items, local_timezone)


class BoMApiError(RuntimeError):
    """Raised when a newer BoM API request returns a non-success status."""

    def __init__(self, status: int, url: str) -> None:
        self.status = status
        self.url = url
        super().__init__(f"BoM API request to {url} returned HTTP {status}")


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
        # The transport module imports our shared constants and base exception.
        from .warning_details_api import fetch_warning_details

        return await fetch_warning_details(self._session, product_id)

    async def warning_image(self, url: str) -> bytes:
        """Retrieve a validated BoM warning graphic through the shared session."""
        from .warning_details_api import fetch_warning_image

        return await fetch_warning_image(self._session, url)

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
    """Convert newer API payloads to the structures consumed by PyBoM."""

    COMPASS_DIRECTIONS = (
        "N",
        "NNE",
        "NE",
        "ENE",
        "E",
        "ESE",
        "SE",
        "SSE",
        "S",
        "SSW",
        "SW",
        "WSW",
        "W",
        "WNW",
        "NW",
        "NNW",
    )

    @staticmethod
    def _timestamp():
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @staticmethod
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

    @staticmethod
    def _speed_mps_to_kmh(speed_mps):
        return None if speed_mps is None else round(speed_mps * 3.6)

    @staticmethod
    def _speed_mps_to_knots(speed_mps):
        return None if speed_mps is None else round(speed_mps * 1.943844)

    @staticmethod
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

    @staticmethod
    def _round_forecast_temperature(temperature):
        if temperature is None:
            return None
        try:
            value = Decimal(str(temperature))
            lower = math.floor(value)
            if value - Decimal(lower) == Decimal("0.5"):
                return lower if lower % 2 else lower + 1
            return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        except (InvalidOperation, ValueError):
            return None

    @classmethod
    def _wind_direction_from_degrees(cls, direction):
        if direction is None:
            return None
        index = int((float(direction) + 11.25) // 22.5) % 16
        return cls.COMPASS_DIRECTIONS[index]

    @staticmethod
    def _uv_category_from_index(uv_index):
        if uv_index is None:
            return None
        if uv_index < 3:
            return "low"
        if uv_index < 6:
            return "moderate"
        if uv_index < 8:
            return "high"
        if uv_index < 11:
            return "veryhigh"
        return "extreme"

    @staticmethod
    def _rain_range_from_precip(precipitation):
        if not precipitation:
            return (None, None)

        low = precipitation.get("exceeding_75percentchance_total_mm")
        high = precipitation.get("exceeding_25percentchance_total_mm")
        if low is None and high is None:
            low = high = precipitation.get("exceeding_50percentchance_total_mm")
        if low is None and high is None:
            return (None, None)

        low_value = None if low is None else max(0, math.floor(low))
        high_value = None if high is None else max(0, round(high))
        if low_value is None:
            low_value = 0 if high_value == 0 else None
        return (low_value, high_value)

    @staticmethod
    def _icon_descriptor_from_code(icon_code, *, is_night=None):
        descriptor = ICON_CODE_MAP.get(icon_code)
        if descriptor == "partly_cloudy":
            if is_night is True:
                return "partly-cloudy-night"
            if is_night is False:
                return "partly-cloudy-day"
        if descriptor in ("sunny", "clear") and is_night is not None:
            return "clear" if is_night else "sunny"
        return descriptor

    @staticmethod
    def _pick_text_detail(daily_text):
        air = (daily_text.get("atm") or {}).get("surf_air") or {}
        weather = air.get("weather") or {}
        for key in (
            "locality_text",
            "metropolitan_text",
            "public_district_text",
            "coast_text",
            "region_text",
            "precis_text",
        ):
            if weather.get(key):
                return weather.get(key)
        return None

    @staticmethod
    def _index_text_by_date(text_items):
        """Merge text payloads requested for multiple areas by forecast date."""
        indexed = {}

        def merge(target, source):
            if not isinstance(source, dict):
                return
            for key, value in source.items():
                if isinstance(value, dict):
                    merge(target.setdefault(key, {}), value)
                elif value is not None and value != "":
                    target[key] = value

        for item in text_items:
            date_value = item.get("date_utc")
            if date_value:
                merge(indexed.setdefault(date_value, {}), item)
        return indexed

    @staticmethod
    def _fire_danger_category(daily_text):
        land = (daily_text.get("terr") or {}).get("surf_land") or {}
        fire_danger = land.get("fire_danger")
        if isinstance(fire_danger, dict):
            rating = fire_danger.get("rating") or fire_danger.get("category")
            default_colour = fire_danger.get("default_colour")
            dark_mode_colour = fire_danger.get("dark_mode_colour")
        else:
            rating = fire_danger if isinstance(fire_danger, str) else None
            default_colour = None
            dark_mode_colour = None

        if isinstance(rating, dict):
            rating = rating.get("fire_district_code") or rating.get(
                "public_district_code"
            )
        if not isinstance(rating, str):
            rating = None

        fallback_colour = (
            FIRE_DANGER_COLOURS.get(rating.casefold())
            if isinstance(rating, str)
            else None
        )
        return rating, {
            "text": rating,
            "default_colour": default_colour or fallback_colour,
            "dark_mode_colour": dark_mode_colour or fallback_colour,
        }

    @staticmethod
    def _pick_precis_text(daily_text):
        air = (daily_text.get("atm") or {}).get("surf_air") or {}
        return (air.get("weather") or {}).get("precis_text")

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
        current_gust = cls._optional_measurement(wind, "gust_speed_10m_mps", minimum=0)
        gust = (
            current_gust
            if current_gust is not None
            else cls._optional_measurement(wind, "gust_speed_10m_max_mps", minimum=0)
        )
        visibility = cls._optional_measurement(
            observation.get("visibility"), "horiz_m", minimum=0
        )

        return {
            "metadata": {
                "response_timestamp": cls._timestamp(),
                "issue_time": observation.get("datetime_utc"),
                "observation_time": observation.get("datetime_utc"),
            },
            "data": {
                "temp": temp.get("dry_bulb_1min_cel"),
                "temp_feels_like": cls._round_observation_temperature(
                    temp.get("apparent_1min_cel")
                ),
                "weather_dew_point": cls._optional_measurement(
                    temp, "dew_pnt_1min_cel"
                ),
                "pressure_msl": cls._optional_measurement(
                    observation.get("pres"), "msl_hpa", minimum=0
                ),
                "visibility_kilometre": (
                    None if visibility is None else visibility / 1000
                ),
                "current_gust_speed_kilometre": cls._speed_mps_to_kmh(current_gust),
                "wind": {
                    "speed_kilometre": cls._speed_mps_to_kmh(speed),
                    "speed_knot": cls._speed_mps_to_knots(speed),
                    "direction": wind.get("dirn_10m_ord")
                    or cls._wind_direction_from_degrees(wind.get("dirn_10m_deg_t")),
                },
                "gust": {
                    "speed_kilometre": cls._speed_mps_to_kmh(gust),
                    "speed_knot": cls._speed_mps_to_knots(gust),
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
        """Convert forecast, astro, and text payloads to PyBoM structures."""
        daily_items = (daily_payload or {}).get("fcst", {}).get("daily", [])
        astro_items = (astro_payload or {}).get("fcst", {}).get("daily", [])
        text_items = (text_payload or {}).get("fcst", {}).get("daily", [])
        precis_items = (precis_text_payload or {}).get("fcst", {}).get("daily", [])

        if now is None:
            now = datetime.now(UTC)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        timezone_info = _daily_forecast_timezone(
            forecast_timezone, daily_payload, hourly_payload, astro_payload
        )
        daily_forecasts_data = cls._daily_forecasts_to_legacy(
            daily_payload,
            daily_items,
            astro_items,
            text_items,
            precis_items,
            now=now,
            timezone_info=timezone_info,
        )
        hourly_forecasts_data = cls._hourly_forecasts_to_legacy(
            hourly_payload, three_hourly_payload, astro_payload, astro_items
        )
        cls._fill_day_zero_icon(
            daily_forecasts_data,
            hourly_forecasts_data,
            daily_items,
            now,
            timezone_info[0],
        )
        return {
            "daily_forecasts_data": daily_forecasts_data,
            "hourly_forecasts_data": hourly_forecasts_data,
        }

    @staticmethod
    def _fill_day_zero_icon(
        daily_forecasts_data, hourly_forecasts_data, daily_items, now, local_timezone
    ):
        """Fill today's missing daily icon from the matching hourly forecast."""
        if (
            not daily_forecasts_data
            or not hourly_forecasts_data
            or local_timezone is None
        ):
            return
        day = daily_forecasts_data["data"][0]
        if day["icon_descriptor"] is not None:
            return

        # Date-only API values represent local dates, not UTC midnight.
        date_value = daily_items[0]["date_utc"]
        start = _parse_utc_timestamp(date_value)
        local_date = (
            start.astimezone(local_timezone).date()
            if start is not None
            else date.fromisoformat(date_value)
        )
        if local_date != now.astimezone(local_timezone).date():
            return

        for hour in hourly_forecasts_data["data"]:
            stamp = _parse_utc_timestamp(hour.get("time"))
            descriptor = hour.get("icon_descriptor")
            if (
                stamp is not None
                and stamp <= now < stamp + timedelta(hours=1)
                and descriptor is not None
                and descriptor in MAP_MDI_ICON
            ):
                day["icon_descriptor"] = descriptor
                day["mdi_icon"] = MAP_MDI_ICON[descriptor]
                # The daily icon is derived, not a genuine daily current condition.
                # Keep resolve_condition on its freshness-checked hourly path.
                day["current_icon_descriptor"] = None
                return

    @classmethod
    def _daily_forecasts_to_legacy(
        cls,
        daily_payload,
        daily_items,
        astro_items,
        text_items,
        precis_items,
        *,
        now=None,
        timezone_info=(None, True),
    ):
        daily_forecasts_data = None
        if daily_items:
            astro_by_date = {
                item.get("date_utc"): item.get("astro") or {} for item in astro_items
            }
            text_by_date = cls._index_text_by_date(text_items)
            precis_by_date = cls._index_text_by_date(precis_items)
            converted_daily = []
            for item in daily_items:
                surf_air = (item.get("atm") or {}).get("surf_air") or {}
                precip = surf_air.get("precip") or {}
                radiation = surf_air.get("radiation") or {}
                astro = astro_by_date.get(item.get("date_utc"), {})
                text_item = text_by_date.get(item.get("date_utc"), {})
                precis_item = precis_by_date.get(item.get("date_utc"), {})
                icon_descriptor = cls._icon_descriptor_from_code(
                    (surf_air.get("weather") or {}).get("icon_code"),
                    is_night=False,
                )
                fire_danger, fire_danger_category = cls._fire_danger_category(text_item)
                uv_max = radiation.get("uv_clear_sky_max_code")
                rain_min, rain_max = cls._rain_range_from_precip(precip)
                temp_max = cls._round_forecast_temperature(surf_air.get("temp_max_cel"))
                temp_min = cls._round_forecast_temperature(surf_air.get("temp_min_cel"))
                rain_chance = precip.get("any_probability_percent")
                forecast_date = item["date_utc"]
                if _parse_utc_timestamp(forecast_date) is None:
                    forecast_date = (
                        f"{date.fromisoformat(forecast_date).isoformat()}T00:00:00Z"
                    )
                converted = {
                    "date": forecast_date,
                    "temp_max": temp_max,
                    "temp_min": temp_min,
                    "icon_descriptor": icon_descriptor,
                    "mdi_icon": MAP_MDI_ICON.get(icon_descriptor)
                    if icon_descriptor is not None
                    else None,
                    "short_text": cls._pick_precis_text(precis_item)
                    or cls._pick_precis_text(text_item),
                    "extended_text": cls._pick_text_detail(text_item),
                    "uv_category": cls._uv_category_from_index(uv_max),
                    "uv_max_index": None if uv_max is None else round(uv_max),
                    "uv_start_time": radiation.get("uv_period_start"),
                    "uv_end_time": radiation.get("uv_period_end"),
                    "rain_amount_min": rain_min,
                    "rain_amount_max": rain_max,
                    "rain_amount_range": (
                        None
                        if rain_min is None or rain_max is None
                        else rain_min
                        if rain_min == rain_max
                        else f"{rain_min}-{rain_max}"
                    ),
                    "rain_chance": None if rain_chance is None else round(rain_chance),
                    "fire_danger": fire_danger,
                    "fire_danger_category": fire_danger_category,
                    "astronomical_sunrise_time": astro.get("sunrise_utc"),
                    "astronomical_sunset_time": astro.get("sunset_utc"),
                    "now_now_label": None,
                    "now_temp_now": None,
                    "now_later_label": None,
                    "now_temp_later": None,
                }
                converted_daily.append(converted)

            if converted_daily:
                cls._fill_now_block(
                    converted_daily,
                    astro_by_date,
                    daily_items,
                    astro_items,
                    now,
                    timezone_info,
                )

            metadata = daily_payload.get("meta") or {}
            daily_forecasts_data = {
                "metadata": {
                    "response_timestamp": metadata.get("issue_time_utc"),
                    "issue_time": metadata.get("issue_time_utc"),
                },
                "data": converted_daily,
            }
        return daily_forecasts_data

    @staticmethod
    def _fill_now_block(
        converted_daily,
        astro_by_date,
        daily_items,
        astro_items,
        now=None,
        timezone_info=(None, True),
    ):
        """Fill day 0's now/later pair the way the legacy API did.

        BOM drops today's minimum once the day is under way, and tonight's
        low falls on tomorrow's date, so the overnight minimum comes from
        day 1 when it is there. Before sunrise, if BOM still sends day 0's
        minimum, that is the low still to come and is used instead. After
        sunset the pair moves on to tonight's low and tomorrow's high.

        ``now`` is for tests; a naive value is taken as UTC.
        """
        today = converted_daily[0]
        tomorrow = converted_daily[1] if len(converted_daily) > 1 else {}
        if now is None:
            now = datetime.now(UTC)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        astro = astro_by_date.get(daily_items[0].get("date_utc"), {})
        sunrise = _parse_utc_timestamp(astro.get("sunrise_utc"))
        sunset = _parse_utc_timestamp(astro.get("sunset_utc"))
        before_sunrise = sunrise is not None and now < sunrise
        after_sunset = sunset is not None and now >= sunset

        local_timezone, allow_utc_fallback = timezone_info
        local_astronomy = (
            _index_astronomy_by_local_date(astro_items, local_timezone)
            if local_timezone is not None
            else {}
        )
        warned_missing_timezone = False
        for day, item in zip(converted_daily, daily_items, strict=True):
            if day["icon_descriptor"] != "sunny":
                continue
            day["current_icon_descriptor"] = day["icon_descriptor"]
            weather = ((item.get("atm") or {}).get("surf_air") or {}).get(
                "weather"
            ) or {}
            original_icon = NewApiPayloadMapper._icon_descriptor_from_code(
                weather.get("icon_code")
            )
            start = _parse_utc_timestamp(item["date_utc"])
            if local_timezone is not None:
                row_date = (
                    start.astimezone(local_timezone).date()
                    if start is not None
                    else date.fromisoformat(item["date_utc"])
                )
                is_today = row_date == now.astimezone(local_timezone).date()
                solar_times = local_astronomy.get(row_date)
                if is_today and row_date not in local_astronomy:
                    _LOGGER.warning(
                        "No astronomical forecast for local date %s", row_date
                    )
            elif start is not None and allow_utc_fallback:
                is_today = start <= now < start + timedelta(days=1)
                solar_times = None
                if is_today:
                    matches = [
                        entry
                        for entry in astro_items
                        if _parse_utc_timestamp(entry.get("date_utc")) == start
                    ]
                    if len(matches) > 1:
                        _LOGGER.warning(
                            "Duplicate astronomical forecast for date %s",
                            item["date_utc"],
                        )
                    elif matches:
                        astro = matches[0].get("astro") or {}
                        rise = _parse_utc_timestamp(astro.get("sunrise_utc"))
                        fall = _parse_utc_timestamp(astro.get("sunset_utc"))
                        if (
                            rise
                            and fall
                            and start <= rise < fall < start + timedelta(days=1)
                        ):
                            solar_times = (rise, fall)
                        else:
                            _LOGGER.warning(
                                "Incomplete or invalid astronomy for date %s",
                                item["date_utc"],
                            )
                    else:
                        _LOGGER.warning(
                            "No astronomical forecast for date %s", item["date_utc"]
                        )
            else:
                if allow_utc_fallback and not warned_missing_timezone:
                    _LOGGER.warning(
                        "Daily forecast timezone is missing; night icon is unknown"
                    )
                    warned_missing_timezone = True
                day["current_icon_descriptor"] = original_icon
                continue
            if is_today:
                if solar_times is None:
                    icon = original_icon
                else:
                    rise, fall = solar_times
                    icon = "clear" if now < rise or now >= fall else "sunny"
                day["current_icon_descriptor"] = icon

        if before_sunrise and today["temp_min"] is not None:
            overnight_min = today["temp_min"]
        elif tomorrow.get("temp_min") is not None:
            overnight_min = tomorrow["temp_min"]
        else:
            overnight_min = today["temp_min"]

        if after_sunset:
            today["now_now_label"] = "Overnight Min"
            today["now_temp_now"] = overnight_min
            today["now_later_label"] = "Tomorrow's Max"
            today["now_temp_later"] = tomorrow.get("temp_max")
        else:
            today["now_now_label"] = "Max"
            today["now_temp_now"] = today["temp_max"]
            today["now_later_label"] = "Overnight Min"
            today["now_temp_later"] = overnight_min

        # v1 kept today's minimum populated from the overnight value once BOM
        # dropped it; dashboards and the weather entity's templow rely on it.
        if today["temp_min"] is None:
            today["temp_min"] = overnight_min

    @classmethod
    def _hourly_forecasts_to_legacy(
        cls, hourly_payload, three_hourly_payload, astro_payload, astro_items
    ):
        hourly_forecasts_data = None
        hourly_items = (hourly_payload or {}).get("fcst", [])
        if hourly_items:
            local_timezone, astronomy = _astronomy_by_local_date(
                hourly_payload, astro_payload, astro_items
            )
            first_astro_date = min(astronomy) if astronomy else None
            missing_astronomy_dates = set()
            three_hourly_buckets = [
                bucket
                for day in (three_hourly_payload or {}).get("fcst", [])
                for bucket in day.get("3hourly", [])
            ]
            converted_hourly = []
            for day in hourly_items:
                for item in day.get("1hourly", []):
                    surf_air = (item.get("atm") or {}).get("surf_air") or {}
                    time_utc = item.get("time_utc")
                    is_night = None
                    if local_timezone is not None:
                        hour = _parse_utc_timestamp(time_utc)
                        if hour is None:
                            _LOGGER.warning("Invalid hourly forecast time %r", time_utc)
                        else:
                            local_date = hour.astimezone(local_timezone).date()
                            solar_times = astronomy.get(local_date)
                            if solar_times is not None:
                                sunrise, sunset = solar_times
                                is_night = hour < sunrise or hour >= sunset
                            elif (
                                local_date not in astronomy
                                and local_date not in missing_astronomy_dates
                            ):
                                if (
                                    first_astro_date is not None
                                    and local_date < first_astro_date
                                ):
                                    # Hourly forecasts just after midnight can still carry
                                    # trailing hours from the previous local day after daily
                                    # astronomy has already rolled forward (#453).
                                    _LOGGER.debug(
                                        "No astronomical forecast for pre-window local date %s",
                                        local_date,
                                    )
                                else:
                                    _LOGGER.warning(
                                        "No astronomical forecast for local date %s",
                                        local_date,
                                    )
                                missing_astronomy_dates.add(local_date)
                    bucket = None
                    if time_utc is not None:
                        bucket = next(
                            (
                                candidate
                                for candidate in three_hourly_buckets
                                if candidate.get("start_time_utc") is not None
                                and candidate.get("end_time_utc") is not None
                                and candidate.get("start_time_utc") <= time_utc
                                and candidate.get("end_time_utc") > time_utc
                            ),
                            None,
                        )
                    bucket_air = ((bucket or {}).get("atm") or {}).get("surf_air") or {}
                    bucket_precip = bucket_air.get("precip") or {}
                    rain_min, rain_max = cls._rain_range_from_precip(bucket_precip)
                    icon_descriptor = cls._icon_descriptor_from_code(
                        (bucket_air.get("weather") or {}).get("icon_code"),
                        is_night=is_night,
                    )
                    wind = surf_air.get("wind") or {}
                    temp = cls._round_forecast_temperature(surf_air.get("temp_cel"))
                    rain_chance = bucket_precip.get("precip_any_probability_percent")
                    wind_speed = wind.get("speed_10m_avg_mps")
                    wind_gust = wind.get("gust_speed_10m_max_mps")
                    converted_hourly.append(
                        {
                            "time": time_utc,
                            "temp": temp,
                            "icon_descriptor": icon_descriptor,
                            "mdi_icon": MAP_MDI_ICON.get(icon_descriptor)
                            if icon_descriptor is not None
                            else None,
                            "rain_amount_min": rain_min,
                            "rain_amount_max": rain_max,
                            "rain_amount_range": (
                                None
                                if rain_min is None or rain_max is None
                                else rain_min
                                if rain_min == rain_max
                                else f"{rain_min} to {rain_max}"
                            ),
                            "rain_chance": None
                            if rain_chance is None
                            else round(rain_chance),
                            "wind_direction": cls._wind_direction_from_degrees(
                                wind.get("dirn_10m_deg_t")
                            ),
                            "wind_speed_kilometre": None
                            if wind_speed is None
                            else round(wind_speed * 3.6),
                            "wind_gust_speed_kilometre": None
                            if wind_gust is None
                            else round(wind_gust * 3.6),
                            "relative_humidity": surf_air.get("hum_relative_percent"),
                            "uv": (surf_air.get("radiation") or {}).get(
                                "uv_clear_sky_code"
                            ),
                            "is_night": is_night,
                        }
                    )

            metadata = hourly_payload.get("meta") or {}
            hourly_forecasts_data = {
                "metadata": {
                    "response_timestamp": metadata.get("issue_time_utc"),
                    "issue_time": metadata.get("issue_time_utc"),
                },
                "data": converted_hourly,
            }

        return hourly_forecasts_data
