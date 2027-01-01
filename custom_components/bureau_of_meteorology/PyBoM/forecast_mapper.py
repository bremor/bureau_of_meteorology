"""Map grid, astronomy and text forecasts to legacy payloads without HTTP."""

import logging
import math
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .mapping_utils import (
    parse_utc_timestamp,
    speed_mps_to_kmh,
    wind_direction_from_degrees,
)
from .weather_mapping import is_daytime_at, resolve_weather, resolve_weather_descriptor

_LOGGER = logging.getLogger(__name__)

FIRE_DANGER_COLOURS = {
    "moderate": "#64bf30",
    "high": "#fedd3a",
}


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
        day_start = parse_utc_timestamp(date_value)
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
        sunrise = parse_utc_timestamp(astro.get("sunrise_utc"))
        sunset = parse_utc_timestamp(astro.get("sunset_utc"))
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
        rating = rating.get("fire_district_code") or rating.get("public_district_code")
    if not isinstance(rating, str):
        rating = None

    fallback_colour = (
        FIRE_DANGER_COLOURS.get(rating.casefold()) if isinstance(rating, str) else None
    )
    return rating, {
        "text": rating,
        "default_colour": default_colour or fallback_colour,
        "dark_mode_colour": dark_mode_colour or fallback_colour,
    }


def _pick_precis_text(daily_text):
    air = (daily_text.get("atm") or {}).get("surf_air") or {}
    return (air.get("weather") or {}).get("precis_text")


def map_forecasts(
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
    daily_forecasts_data = _daily_forecasts_to_legacy(
        daily_payload,
        daily_items,
        astro_items,
        text_items,
        precis_items,
        now=now,
        timezone_info=timezone_info,
    )
    hourly_forecasts_data = _hourly_forecasts_to_legacy(
        hourly_payload, three_hourly_payload, astro_payload, astro_items
    )
    _fill_day_zero_icon(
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


def _fill_day_zero_icon(
    daily_forecasts_data, hourly_forecasts_data, daily_items, now, local_timezone
):
    """Fill today's missing daily icon from the matching hourly forecast."""
    if not daily_forecasts_data or not hourly_forecasts_data or local_timezone is None:
        return
    day = daily_forecasts_data["data"][0]
    if day["icon_descriptor"] is not None:
        return

    # Date-only API values represent local dates, not UTC midnight.
    date_value = daily_items[0]["date_utc"]
    start = parse_utc_timestamp(date_value)
    local_date = (
        start.astimezone(local_timezone).date()
        if start is not None
        else date.fromisoformat(date_value)
    )
    if local_date != now.astimezone(local_timezone).date():
        return

    for hour in hourly_forecasts_data["data"]:
        stamp = parse_utc_timestamp(hour.get("time"))
        if stamp is not None and stamp <= now < stamp + timedelta(hours=1):
            presentation = resolve_weather(hour.get("icon_descriptor"), is_daytime=True)
            if presentation.icon is None:
                continue
            day["icon_descriptor"] = presentation.descriptor
            day["mdi_icon"] = presentation.icon
            # The daily icon is derived, not a genuine daily current condition.
            # Keep resolve_condition on its freshness-checked hourly path.
            day["current_icon_descriptor"] = None
            return


def _daily_forecasts_to_legacy(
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
        text_by_date = _index_text_by_date(text_items)
        precis_by_date = _index_text_by_date(precis_items)
        converted_daily = []
        for item in daily_items:
            surf_air = (item.get("atm") or {}).get("surf_air") or {}
            precip = surf_air.get("precip") or {}
            radiation = surf_air.get("radiation") or {}
            astro = astro_by_date.get(item.get("date_utc"), {})
            text_item = text_by_date.get(item.get("date_utc"), {})
            precis_item = precis_by_date.get(item.get("date_utc"), {})
            presentation = resolve_weather(
                (surf_air.get("weather") or {}).get("icon_code"),
                is_daytime=True,
            )
            fire_danger, fire_danger_category = _fire_danger_category(text_item)
            uv_max = radiation.get("uv_clear_sky_max_code")
            rain_min, rain_max = _rain_range_from_precip(precip)
            temp_max = _round_forecast_temperature(surf_air.get("temp_max_cel"))
            temp_min = _round_forecast_temperature(surf_air.get("temp_min_cel"))
            rain_chance = precip.get("any_probability_percent")
            forecast_date = item["date_utc"]
            if parse_utc_timestamp(forecast_date) is None:
                forecast_date = (
                    f"{date.fromisoformat(forecast_date).isoformat()}T00:00:00Z"
                )
            converted = {
                "date": forecast_date,
                "temp_max": temp_max,
                "temp_min": temp_min,
                "icon_descriptor": presentation.descriptor,
                "mdi_icon": presentation.icon,
                "short_text": _pick_precis_text(precis_item)
                or _pick_precis_text(text_item),
                "extended_text": _pick_text_detail(text_item),
                "uv_category": _uv_category_from_index(uv_max),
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

        local_astronomy = {}
        if converted_daily:
            local_astronomy = _fill_now_block(
                converted_daily,
                astro_by_date,
                daily_items,
                astro_items,
                now,
                timezone_info,
            )

        metadata = daily_payload.get("meta") or {}
        daily_forecasts_data = {
            # Internal, validated astronomy, independent of the daily icon.
            "solar_times_by_date": {
                local_date.isoformat(): times
                for local_date, times in local_astronomy.items()
                if times is not None
            },
            "metadata": {
                "response_timestamp": metadata.get("issue_time_utc"),
                "issue_time": metadata.get("issue_time_utc"),
            },
            "data": converted_daily,
        }
    return daily_forecasts_data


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
    sunrise = parse_utc_timestamp(astro.get("sunrise_utc"))
    sunset = parse_utc_timestamp(astro.get("sunset_utc"))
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
        day["current_icon_descriptor"] = day["icon_descriptor"]
        weather = ((item.get("atm") or {}).get("surf_air") or {}).get("weather") or {}
        original_icon = resolve_weather_descriptor(weather.get("icon_code"))
        day["current_is_daytime"] = None
        start = parse_utc_timestamp(item["date_utc"])
        if local_timezone is not None:
            row_date = (
                start.astimezone(local_timezone).date()
                if start is not None
                else date.fromisoformat(item["date_utc"])
            )
            is_today = row_date == now.astimezone(local_timezone).date()
            solar_times = local_astronomy.get(row_date)
            if is_today and row_date not in local_astronomy:
                _LOGGER.warning("No astronomical forecast for local date %s", row_date)
        elif start is not None and allow_utc_fallback:
            is_today = start <= now < start + timedelta(days=1)
            solar_times = None
            if is_today:
                matches = [
                    entry
                    for entry in astro_items
                    if parse_utc_timestamp(entry.get("date_utc")) == start
                ]
                if len(matches) > 1:
                    _LOGGER.warning(
                        "Duplicate astronomical forecast for date %s",
                        item["date_utc"],
                    )
                elif matches:
                    astro = matches[0].get("astro") or {}
                    rise = parse_utc_timestamp(astro.get("sunrise_utc"))
                    fall = parse_utc_timestamp(astro.get("sunset_utc"))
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
            is_daytime = is_daytime_at(now, solar_times)
            day["current_is_daytime"] = is_daytime
            day["current_icon_descriptor"] = resolve_weather_descriptor(
                original_icon, is_daytime
            )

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
    return local_astronomy


def _hourly_forecasts_to_legacy(
    hourly_payload, three_hourly_payload, astro_payload, astro_items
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
                    hour = parse_utc_timestamp(time_utc)
                    if hour is None:
                        _LOGGER.warning("Invalid hourly forecast time %r", time_utc)
                    else:
                        local_date = hour.astimezone(local_timezone).date()
                        solar_times = astronomy.get(local_date)
                        if solar_times is not None:
                            is_night = not is_daytime_at(hour, solar_times)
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
                rain_min, rain_max = _rain_range_from_precip(bucket_precip)
                presentation = resolve_weather(
                    (bucket_air.get("weather") or {}).get("icon_code"),
                    is_daytime=None if is_night is None else not is_night,
                )
                wind = surf_air.get("wind") or {}
                temp = _round_forecast_temperature(surf_air.get("temp_cel"))
                rain_chance = bucket_precip.get("precip_any_probability_percent")
                wind_speed = wind.get("speed_10m_avg_mps")
                wind_gust = wind.get("gust_speed_10m_max_mps")
                converted_hourly.append(
                    {
                        "time": time_utc,
                        "temp": temp,
                        "icon_descriptor": presentation.descriptor,
                        "mdi_icon": presentation.icon,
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
                        "wind_direction": wind_direction_from_degrees(
                            wind.get("dirn_10m_deg_t")
                        ),
                        "wind_speed_kilometre": speed_mps_to_kmh(wind_speed),
                        "wind_gust_speed_kilometre": speed_mps_to_kmh(wind_gust),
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
