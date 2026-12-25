"""Execute production weather properties without a Home Assistant installation.

The real properties and condition mappings are compiled from their source AST.
Only the framework base and clock are replaced. This is an offline wiring test,
not a running Home Assistant integration test.
"""

import ast
import importlib.util
import sys
import unittest
from datetime import UTC, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
spec = importlib.util.spec_from_file_location(
    "bom_conditions_wiring", ROOT / "conditions.py"
)
assert spec is not None
assert spec.loader is not None
conditions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conditions)


# Import the real framework-independent resolver without loading HA.
sys.path.insert(0, str(ROOT))
try:
    from PyBoM.weather_icons import resolve_weather_descriptor, resolve_weather_icon
finally:
    sys.path.pop(0)


def mapping(path, name):
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return ast.literal_eval(node.value)
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"Mapping {name} not found")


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
            "timezone": timezone,
            "resolve_condition_with_daytime": conditions.resolve_condition_with_daytime,
            "resolve_weather_descriptor": resolve_weather_descriptor,
            "resolve_weather_icon": resolve_weather_icon,
            "MAP_CONDITION": mapping(ROOT / "const.py", "MAP_CONDITION"),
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

    def test_current_daylight_corrects_partly_cloudy_icon(self):
        row = self.weather.collector.daily_forecasts_data["data"][0]
        row.update(icon_descriptor="partly-cloudy-day", current_is_daytime=False)
        self.assertEqual(self.weather.condition, "partlycloudy")
        self.assertEqual(self.weather.icon, "mdi:weather-night-partly-cloudy")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "daily", "is_daytime": False},
        )

    def test_overcast_at_night_stays_cloudy(self):
        row = self.weather.collector.hourly_forecasts_data["data"][0]
        row.update(icon_descriptor="cloudy", is_night=True)
        self.assertEqual(self.weather.condition, "cloudy")
        self.assertEqual(self.weather.icon, "mdi:weather-cloudy")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "hourly", "is_daytime": False},
        )

    def test_missing_data_does_not_become_sunny(self):
        self.weather.collector.hourly_forecasts_data = None
        self.assertIsNone(self.weather.condition)
        self.assertIsNone(self.weather.icon)
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "unavailable", "is_daytime": None},
        )

    def test_daily_icon_is_preferred_when_present(self):
        self.weather.collector.daily_forecasts_data["data"][0]["icon_descriptor"] = (
            "clear"
        )
        self.assertEqual(self.weather.condition, "clear-night")
        self.assertEqual(self.weather.icon, "mdi:weather-night")
        self.assertEqual(
            self.weather.extra_state_attributes,
            {"condition_source": "daily", "is_daytime": None},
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
