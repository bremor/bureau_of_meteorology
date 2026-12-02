"""Offline bulletin parsing tests using synthetic content only."""

import sys
from copy import deepcopy
from pathlib import Path

import pytest

# Match the HA-independent import pattern used by the Stage 1 tests.
PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_parser import parse_warning_bulletin


def bulletin(message, warning_type="severe_thunderstorm_warning"):
    """Build a synthetic envelope matching the Stage 1 response contract."""
    return {
        "metadata": {},
        "data": {
            "id": "TEST_IDQ00000",
            "type": warning_type,
            "message": message,
        },
    }


@pytest.mark.parametrize(
    "message",
    [
        "<p>Summary: Storms are possible.</p><p>Weather Situation: A trough is present.</p>",
        "<h3>Warning Summary</h3><p>Storms are possible.</p>"
        "<h3>Weather Situation:</h3><p>A trough is present.</p>",
        "<p><b>Summary:</b> Storms are possible.</p>"
        "<p><strong>Weather Situation:</strong> A trough is present.</p>",
        "<div>Summary:<br>Storms are possible.<br>"
        "Weather Situation:<br>A trough is present.</div>",
        "SUMMARY: Storms are possible.\nWEATHER SITUATION: A trough is present.",
        "Summary\nStorms are possible.\nWeather Situation\nA trough is present.",
        "<p>  summary : Storms are possible. </p>"
        "<p> WEATHER SITUATION : A trough is present. </p>",
        "<p>Summary: Storms are possible.<p>Weather Situation: A trough is present.",
    ],
)
def test_supported_label_formats(message):
    assert parse_warning_bulletin(bulletin(message)) == {
        "summary": "Storms are possible.",
        "weather_situation": "A trough is present.",
    }


@pytest.mark.parametrize(
    "warning_type",
    [
        "severe_thunderstorm_warning",
        "severe_weather_warning",
        "marine_wind_warning",
        "heatwave_warning",
        "fire_weather_warning",
        "tropical_cyclone_warning",
        "sheep_graziers_warning",
        "hazardous_surf_warning",
    ],
)
def test_labelled_fields_independent_of_warning_type(warning_type):
    payload = bulletin("<p>Summary: Synthetic warning.</p>", warning_type)
    assert parse_warning_bulletin(payload) == {"summary": "Synthetic warning."}


@pytest.mark.parametrize("warning_type", ["flood_warning", "flood_watch"])
def test_documented_flood_layout_with_synthetic_text(warning_type):
    message = (
        '<div class="product"><p class="p-id">IDQ00000</p>Issuing authority'
        "<h2>Minor Flood Warning for Example River</h2>"
        '<p class="date">Issued at 10 am today</p>'
        "<p>Flood Warning Number: 2</p>"
        "<p>MINOR FLOODING AT EXAMPLE TOWN</p>"
        "<p>Water levels are rising.</p>"
        "<h3>Example River:</h3><p>More information.</p>"
        "<h3>Flood Safety Advice:</h3><p>Safety information.</p>"
        "<h3>Next Issue:</h3><p>Tomorrow.</p>"
        "<h3>Latest River Heights:</h3><table><tr><td>2.0</td></tr></table></div>"
    )
    assert parse_warning_bulletin(bulletin(message, warning_type)) == {
        "summary": "MINOR FLOODING AT EXAMPLE TOWN"
    }


def test_explicit_summary_overrides_flood_lead():
    message = (
        "<h2>Flood Warning</h2><p>Introductory text.</p>"
        "<h3>Summary</h3><p>Explicit summary.</p>"
    )
    assert parse_warning_bulletin(bulletin(message, "flood_warning")) == {
        "summary": "Explicit summary."
    }


@pytest.mark.parametrize(
    "message",
    [
        "<h2>Flood Warning</h2><h3>River details</h3><p>River details.</p>",
        "<h2>Flood Warning</h2><p>Flood Safety Advice: Stay safe.</p>",
        "<h2>Flood Warning</h2><p>Weather Situation: A trough.</p>",
        "<p>Unlabelled content.</p>",
        "<h2>Unrelated title</h2><p>Unlabelled content.</p>",
        "<h2>Flood Warning</h2><p>Flood Warning Number: 2</p>",
    ],
)
def test_flood_fallback_does_not_cross_section_boundary(message):
    result = parse_warning_bulletin(bulletin(message, "flood_warning"))
    assert "summary" not in result


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "<p>Summary:</p><h3>Weather Situation:</h3><p>A trough.</p>",
            {"weather_situation": "A trough."},
        ),
        ("<h3>Summary</h3><p>  </p><h3>Next Issue</h3><p>Tomorrow.</p>", {}),
        ("<p>Weather Situation:</p><p>Safety Advice: Stay safe.</p>", {}),
        ("<p>Summary: First.</p><p>Summary: Second.</p>", {"summary": "First."}),
        (
            "<h3>Weather Situation</h3><p>First.</p><p>Second.</p>",
            {"weather_situation": "First."},
        ),
        ("<h2>Severe Weather Warning</h2><p>A trough is present.</p>", {}),
        ("<p>Weather Situation: A trough.</p>", {"weather_situation": "A trough."}),
        (
            "<p>Summary: A &amp; B&nbsp;are <em>likely</em>.</p>",
            {"summary": "A & B are likely."},
        ),
        ("<p>Summary: Wind &lt; 50 km/h.</p>", {"summary": "Wind < 50 km/h."}),
        (
            "<p>Summary: A <a href='https://example.invalid'>storm</a>.</p>",
            {"summary": "A storm."},
        ),
        (
            "<p>Summary: A storm.<img src='data:image/png;base64,AAAA'></p>",
            {"summary": "A storm."},
        ),
        (
            "<script>Summary: Fake.</script><style>Weather Situation: Fake.</style><p>Summary: Real.</p>",
            {"summary": "Real."},
        ),
        ("<table><tr><td><p>Summary: Not a bulletin.</p></td></tr></table>", {}),
        ("<svg><text>Summary: Not a bulletin.</text></svg>", {}),
        ("<p>Summary: &lt;img src='example'&gt;</p>", {}),
        ("<p>Summary: data:image/png;base64,AAAA</p>", {}),
        (
            "<!-- Summary: Hidden. --><p>Weather Situation: Visible.</p>",
            {"weather_situation": "Visible."},
        ),
        ("<html><h1>Access denied</h1><p>Request blocked.</p></html>", {}),
        ("<p>Summary:</p>", {}),
        ("<p>Summary: Incomplete paragraph", {"summary": "Incomplete paragraph"}),
    ],
)
def test_optional_fields_and_plain_text_safety(message, expected):
    assert parse_warning_bulletin(bulletin(message)) == expected


@pytest.mark.parametrize(
    "payload",
    [
        None,
        123,
        [],
        "text",
        {},
        {"data": None},
        {"data": []},
        {"data": {}},
        {"data": {"message": None}},
        {"data": {"message": 1}},
        {"data": {"message": []}},
        {"data": {"message": ""}},
        {"data": {"message": "  \n  "}},
    ],
)
def test_invalid_payloads(payload):
    assert parse_warning_bulletin(payload) == {}


def test_input_is_not_modified_and_results_are_independent():
    payload = bulletin("<p>Summary: Synthetic summary.</p>")
    original = deepcopy(payload)
    first = parse_warning_bulletin(payload)
    first["summary"] = "Changed by caller."
    assert parse_warning_bulletin(payload) == {"summary": "Synthetic summary."}
    assert payload == original


@pytest.mark.parametrize(
    "separator",
    [
        "<table><tr><td>1.0</td></tr></table>",
        "<hr>",
        "<p>data:image/png;base64,AAAA</p>",
    ],
)
def test_label_does_not_cross_discarded_content(separator):
    message = f"<h3>Weather Situation</h3>{separator}<p>Unrelated information.</p>"
    assert parse_warning_bulletin(bulletin(message)) == {}
