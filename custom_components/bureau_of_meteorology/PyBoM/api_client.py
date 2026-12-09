"""Client and payload adapters for BoM's newer place/grid/station API."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import ROUND_DOWN, Decimal
from typing import ClassVar
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from .const import MAP_MDI_ICON

API_BASE = "https://api.bom.gov.au/apikey/v1"
PLACE_AUTOCOMPLETE_URL = f"{API_BASE}/locations/places/autocomplete"
PLACE_SEARCH_URL = f"{API_BASE}/locations/places/search"
PLACE_DETAILS_URL = f"{API_BASE}/locations/places/details/place"
PLACE_AUTOCOMPLETE_FILTER = (
    "nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB,"
    "match_coastal_status:true"
)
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


def _astronomy_by_local_date(hourly_payload, astro_payload, astro_items):
    """Index complete astronomical data by local date."""
    hourly_timezone = (hourly_payload.get("meta") or {}).get("local_timezone")
    astro_timezone = ((astro_payload or {}).get("meta") or {}).get("local_timezone")
    if hourly_timezone and astro_timezone and hourly_timezone != astro_timezone:
        _LOGGER.warning("Hourly and astronomical forecast timezones do not match")
        return None, {}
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
    return local_timezone, astronomy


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
        """Fetch latest surface-air observations for multiple stations."""
        if not station_ids or isinstance(station_ids, str):
            raise ValueError("A non-empty sequence of station IDs is required")
        params = [("bom_stn_num", str(station_id)) for station_id in station_ids]
        params.append(("include_qc_results", "false"))
        return await self._get_json(
            f"{API_BASE}/observations/latest-list/atm/surf_air", params=params
        )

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

    ICON_CODE_MAP: ClassVar[dict[int, str]] = {
        1: "sunny",
        2: "clear",
        3: "partly_cloudy",
        4: "cloudy",
        6: "haze",
        8: "light_showers",
        9: "windy",
        10: "fog",
        11: "showers",
        12: "rain",
        13: "dust",
        14: "frost",
        15: "snow",
        16: "storms",
        17: "light_showers",
    }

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
    def _speed_mps_to_kmh(speed_mps):
        return None if speed_mps is None else round(speed_mps * 3.6)

    @staticmethod
    def _speed_mps_to_knots(speed_mps):
        return None if speed_mps is None else round(speed_mps * 1.943844)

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

    @classmethod
    def _icon_descriptor_from_code(cls, icon_code):
        return cls.ICON_CODE_MAP.get(icon_code)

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
        cls, place_details, observation_payload, *, station=None
    ):
        """Convert a station observation to the legacy observations structure."""
        place = place_details.get("place", {})
        nearest = (place.get("location_hierarchy", {}) or {}).get("nearest") or {}
        selected = nearest if station is None else station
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
        gust = (
            wind.get("gust_speed_10m_mps")
            if wind.get("gust_speed_10m_mps") is not None
            else wind.get("gust_speed_10m_max_mps")
        )

        return {
            "metadata": {
                "response_timestamp": cls._timestamp(),
                "issue_time": observation.get("datetime_utc"),
                "observation_time": observation.get("datetime_utc"),
            },
            "data": {
                "temp": (
                    None
                    if temp.get("dry_bulb_1min_cel") is None
                    else round(temp.get("dry_bulb_1min_cel"))
                ),
                "temp_feels_like": (
                    None
                    if temp.get("apparent_1min_cel") is None
                    else round(temp.get("apparent_1min_cel"), 1)
                ),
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
                    "bom_id": str(identity.get("bom_stn_num") or selected.get("id")),
                    "name": identity.get("bom_stn_name") or selected.get("name"),
                    "distance": selected.get("distance"),
                },
            },
        }

    @classmethod
    def warnings_to_legacy(cls, warnings_payload):
        """Convert coordinate warnings to the legacy warnings structure."""
        warning_types = {
            "WST": "severe_thunderstorm_warning",
            "STW": "severe_thunderstorm_warning",
            "WSW": "severe_weather_warning",
            "SWW": "severe_weather_warning",
        }
        warnings = []
        for item in warnings_payload["warnings"]:
            warning = dict(item)
            warning_type = warning.get("type")
            if isinstance(warning_type, str):
                warning["type"] = warning_types.get(warning_type, warning_type)
            if "issue_datetime_utc" in warning:
                warning["issue_time"] = warning["issue_datetime_utc"]
            if "expires_datetime_utc" in warning:
                warning["expiry_time"] = warning["expires_datetime_utc"]
            issue_type = warning.get("issue_type")
            severity = warning.get("severity_code")
            if not isinstance(severity, (str, list)):
                severity = []
            if isinstance(issue_type, str) or "CAN" in severity:
                phase = issue_type.casefold() if isinstance(issue_type, str) else ""
                if phase.startswith("cancel") or "CAN" in severity:
                    phase = "cancelled"
                warning["phase"] = phase
            warnings.append(warning)
        return {
            "metadata": {"response_timestamp": cls._timestamp()},
            "data": warnings,
        }

    @classmethod
    def forecasts_to_legacy(
        cls,
        daily_payload,
        hourly_payload,
        three_hourly_payload,
        astro_payload,
        text_payload,
        precis_text_payload=None,
    ):
        """Convert forecast, astro, and text payloads to PyBoM structures."""
        daily_items = (daily_payload or {}).get("fcst", {}).get("daily", [])
        astro_items = (astro_payload or {}).get("fcst", {}).get("daily", [])
        text_items = (text_payload or {}).get("fcst", {}).get("daily", [])
        precis_items = (precis_text_payload or {}).get("fcst", {}).get("daily", [])

        daily_forecasts_data = cls._daily_forecasts_to_legacy(
            daily_payload, daily_items, astro_items, text_items, precis_items
        )
        hourly_forecasts_data = cls._hourly_forecasts_to_legacy(
            hourly_payload, three_hourly_payload, astro_payload, astro_items
        )
        return {
            "daily_forecasts_data": daily_forecasts_data,
            "hourly_forecasts_data": hourly_forecasts_data,
        }

    @classmethod
    def _daily_forecasts_to_legacy(
        cls, daily_payload, daily_items, astro_items, text_items, precis_items
    ):
        daily_forecasts_data = None
        if daily_items:
            astro_by_date = {
                item.get("date_utc"): item.get("astro") or {} for item in astro_items
            }
            text_by_date = cls._index_text_by_date(text_items)
            precis_by_date = cls._index_text_by_date(precis_items)
            converted_daily = []
            for index, item in enumerate(daily_items):
                surf_air = (item.get("atm") or {}).get("surf_air") or {}
                precip = surf_air.get("precip") or {}
                radiation = surf_air.get("radiation") or {}
                astro = astro_by_date.get(item.get("date_utc"), {})
                text_item = text_by_date.get(item.get("date_utc"), {})
                precis_item = precis_by_date.get(item.get("date_utc"), {})
                icon_descriptor = cls._icon_descriptor_from_code(
                    (surf_air.get("weather") or {}).get("icon_code")
                )
                fire_danger, fire_danger_category = cls._fire_danger_category(text_item)
                uv_max = radiation.get("uv_clear_sky_max_code")
                rain_min, rain_max = cls._rain_range_from_precip(precip)
                temp_max = surf_air.get("temp_max_cel")
                temp_min = surf_air.get("temp_min_cel")
                rain_chance = precip.get("any_probability_percent")
                forecast_date = item["date_utc"]
                if _parse_utc_timestamp(forecast_date) is None:
                    forecast_date = (
                        f"{date.fromisoformat(forecast_date).isoformat()}T00:00:00Z"
                    )
                converted = {
                    "date": forecast_date,
                    "temp_max": None if temp_max is None else round(temp_max),
                    "temp_min": None if temp_min is None else round(temp_min),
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
                if index == 0:
                    converted["now_now_label"] = "Max"
                    converted["now_temp_now"] = converted["temp_max"]
                    converted["now_later_label"] = "Overnight Min"
                    converted["now_temp_later"] = converted["temp_min"]
                converted_daily.append(converted)

            metadata = daily_payload.get("meta") or {}
            daily_forecasts_data = {
                "metadata": {
                    "response_timestamp": metadata.get("issue_time_utc"),
                    "issue_time": metadata.get("issue_time_utc"),
                },
                "data": converted_daily,
            }
        return daily_forecasts_data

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
                        (bucket_air.get("weather") or {}).get("icon_code")
                    )
                    wind = surf_air.get("wind") or {}
                    temp = surf_air.get("temp_cel")
                    rain_chance = bucket_precip.get("precip_any_probability_percent")
                    wind_speed = wind.get("speed_10m_avg_mps")
                    wind_gust = wind.get("gust_speed_10m_max_mps")
                    converted_hourly.append(
                        {
                            "time": time_utc,
                            "temp": None if temp is None else round(temp, 1),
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
