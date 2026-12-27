"""Execute production weather properties without a Home Assistant installation.

The weather properties are compiled from their source AST and call the real
condition resolver. The framework base and clock are replaced. This is an offline wiring test,
not a running Home Assistant integration test.
"""

import ast
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from custom_components.bureau_of_meteorology import conditions

ROOT = Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"


class WeatherWiringTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 22, 15, 30, tzinfo=UTC)
        tree = ast.parse((ROOT / "weather.py").read_text(encoding="utf-8"))
        node = next(
            n
            for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name == "WeatherBase"
        )
        wanted = {
            "_current_condition",
            "condition",
            "icon",
            "extra_state_attributes",
            "available",
        }
        node.body = [
            n for n in node.body if isinstance(n, ast.FunctionDef) and n.name in wanted
        ]
        node.bases = []
        namespace = {
            "datetime": SimpleNamespace(now=lambda zone: self.now),
            "UTC": UTC,
            "resolve_current_weather": conditions.resolve_current_weather,
        }
        exec(  # noqa: S102 - executes only the local production source AST under test.
            compile(
                ast.Module(body=[node], type_ignores=[]),
                "<production weather properties>",
                "exec",
            ),
            namespace,
        )
        self.weather = namespace["WeatherBase"]()
        self.weather.coordinator = SimpleNamespace(last_update_success=True)
        self.weather.collector = SimpleNamespace(
            last_update_success=True,
            locations_data={"data": {"timezone": "Australia/Perth"}},
            daily_forecasts_data={
                "data": [{"date": "2026-10-21T16:00:00Z", "icon_descriptor": None}]
            },
            hourly_forecasts_data={
                "data": [{"time": "2026-10-22T15:00:00Z", "icon_descriptor": "rain"}]
            },
            _cache={
                k: {"timestamp": self.now.timestamp()}
                for k in ("daily_forecasts", "hourly_forecasts")
            },
        )

    def test_current_hour_flows_through_condition_icon_and_provenance(self):
        self.assertEqual(self.weather.condition, "rainy")
        self.assertEqual(self.weather.icon, "mdi:weather-pouring")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "hourly", "is_daytime": None},
        )
        self.assertTrue(self.weather.available)

    def set_solar_times(self):
        # 06:00 and 18:00 local Perth time on 22 October.
        self.weather.collector.daily_forecasts_data["solar_times_by_date"] = {
            "2026-10-22": (
                datetime(2026, 10, 21, 22, tzinfo=UTC),
                datetime(2026, 10, 22, 10, tzinfo=UTC),
            )
        }

    def test_current_daylight_corrects_partly_cloudy_icon(self):
        self.set_solar_times()
        row = self.weather.collector.hourly_forecasts_data["data"][0]
        row.update(icon_descriptor="partly-cloudy-day", is_night=False)
        self.assertEqual(self.weather.condition, "partlycloudy")
        self.assertEqual(self.weather.icon, "mdi:weather-night-partly-cloudy")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "hourly", "is_daytime": False},
        )

    def test_sunny_daily_does_not_override_overcast_night(self):
        daily = self.weather.collector.daily_forecasts_data["data"][0]
        hourly = self.weather.collector.hourly_forecasts_data["data"][0]
        hourly.update(icon_descriptor="cloudy", is_night=True)
        daily.update(icon_descriptor="sunny", current_icon_descriptor="clear")
        self.assertEqual(self.weather.condition, "cloudy")
        self.assertEqual(self.weather.icon, "mdi:weather-cloudy")
        self.assertIsNone(self.weather.extra_state_attributes["is_daytime"])
        self.set_solar_times()
        self.assertEqual(self.weather.condition, "cloudy")
        self.assertEqual(self.weather.icon, "mdi:weather-cloudy")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "hourly", "is_daytime": False},
        )

    def test_current_daylight_changes_with_clock_without_remapping(self):
        self.set_solar_times()
        self.weather.collector.daily_forecasts_data["solar_times_by_date"][
            "2026-10-22"
        ] = (
            datetime(2026, 10, 21, 22, tzinfo=UTC),
            datetime(2026, 10, 22, 10, 15, tzinfo=UTC),
        )
        self.now = datetime(2026, 10, 22, 10, 14, tzinfo=UTC)
        for entry in self.weather.collector._cache.values():
            entry["timestamp"] = self.now.timestamp()
        self.weather.collector.hourly_forecasts_data["data"] = [
            {"time": "2026-10-22T10:00:00Z", "icon_descriptor": "sunny"},
        ]
        self.assertEqual(self.weather.condition, "sunny")
        self.now = datetime(2026, 10, 22, 10, 15, tzinfo=UTC)
        self.assertEqual(self.weather.condition, "clear-night")
        self.assertEqual(self.weather.icon, "mdi:weather-night")

    def test_stale_astronomy_is_unknown_without_changing_cloudy(self):
        self.set_solar_times()
        self.weather.collector._cache["daily_forecasts"]["timestamp"] -= 901
        self.weather.collector.hourly_forecasts_data["data"][0].update(
            icon_descriptor="cloudy", is_night=True
        )
        self.assertEqual(self.weather.condition, "cloudy")
        self.assertIsNone(self.weather.extra_state_attributes["is_daytime"])

    def test_missing_data_does_not_become_sunny(self):
        self.weather.collector.hourly_forecasts_data = None
        self.assertIsNone(self.weather.condition)
        self.assertIsNone(self.weather.icon)
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "unavailable", "is_daytime": None},
        )

    def test_daily_icon_is_not_current_when_current_hour_missing(self):
        self.set_solar_times()
        self.weather.collector.hourly_forecasts_data = None
        self.weather.collector.daily_forecasts_data["data"][0]["icon_descriptor"] = (
            "sunny"
        )
        self.assertIsNone(self.weather.condition)
        self.assertIsNone(self.weather.icon)
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "unavailable", "is_daytime": False},
        )

    def test_failed_update_marks_weather_unavailable_and_recovery_restores_it(self):
        self.weather.coordinator.last_update_success = False
        self.assertFalse(self.weather.available)
        self.weather.coordinator.last_update_success = True
        self.assertTrue(self.weather.available)

    def test_swallowed_collector_failure_is_unavailable_until_recovery(self):
        # The coordinator sees a normally returned coroutine even when the
        # collector has kept its cache after exhausted retries.
        self.weather.collector.last_update_success = False
        self.assertTrue(self.weather.coordinator.last_update_success)
        self.assertFalse(self.weather.available)
        self.weather.collector.last_update_success = True
        self.assertTrue(self.weather.available)

    def test_expired_fallback_cannot_be_presented_as_current(self):
        self.weather.collector._cache["hourly_forecasts"]["timestamp"] -= 901
        self.assertIsNone(self.weather.condition)
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "unavailable", "is_daytime": None},
        )

    def test_clear_descriptor_flows_through_weather_condition(self):
        self.weather.collector.hourly_forecasts_data["data"][0]["icon_descriptor"] = (
            "clear"
        )
        self.assertEqual(self.weather.condition, "clear-night")
        self.assertEqual(self.weather.icon, "mdi:weather-night")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "hourly", "is_daytime": None},
        )

    def test_legacy_and_v2_icon_descriptors_flow_through_weather_condition(self):
        cases = (
            (("hazy", "haze", "dusty", "dust"), "cloudy", "mdi:weather-hazy"),
            (("fog",), "fog", "mdi:weather-fog"),
            (("light_shower", "light_showers"), "rainy", "mdi:weather-light-showers"),
            (("shower", "showers"), "rainy", "mdi:weather-rainy"),
            (("storm", "storms"), "lightning-rainy", "mdi:weather-lightning-rainy"),
            (
                ("partly-cloudy-day", "partly_cloudy"),
                "partlycloudy",
                "mdi:weather-partly-cloudy",
            ),
            (
                ("partly-cloudy-night",),
                "partlycloudy",
                "mdi:weather-night-partly-cloudy",
            ),
            (("frost",), "snowy", "mdi:snowflake-melt"),
            (("snow",), "snowy", "mdi:weather-snowy"),
        )
        row = self.weather.collector.hourly_forecasts_data["data"][0]
        for descriptors, condition, icon in cases:
            for descriptor in descriptors:
                with self.subTest(descriptor=descriptor):
                    row["icon_descriptor"] = descriptor
                    self.assertEqual(self.weather.condition, condition)
                    self.assertEqual(self.weather.icon, icon)


if __name__ == "__main__":
    unittest.main()
