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
        (
            "<h3>Warning Summary</h3><p>Storms are possible.</p>"
            "<h3>Weather Situation:</h3><p>A trough is present.</p>"
        ),
        (
            "<p><b>Summary:</b> Storms are possible.</p>"
            "<p><strong>Weather Situation:</strong> A trough is present.</p>"
        ),
        (
            "<div>Summary:<br>Storms are possible.<br>"
            "Weather Situation:<br>A trough is present.</div>"
        ),
        "SUMMARY: Storms are possible.\nWEATHER SITUATION: A trough is present.",
        "Summary\nStorms are possible.\nWeather Situation\nA trough is present.",
        (
            "<p>  summary : Storms are possible. </p>"
            "<p> WEATHER SITUATION : A trough is present. </p>"
        ),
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
        '<h2>Minor Flood Warning for Example River</h2>'
        '<p class="date">Issued at 10 am today</p>'
        '<p>Flood Warning Number: 2</p>'
        '<p>MINOR FLOODING AT EXAMPLE TOWN</p>'
        '<p>Water levels are rising.</p>'
        '<h3>Example River:</h3><p>More information.</p>'
        '<h3>Flood Safety Advice:</h3><p>Safety information.</p>'
        '<h3>Next Issue:</h3><p>Tomorrow.</p>'
        '<h3>Latest River Heights:</h3><table><tr><td>2.0</td></tr></table></div>'
    )
    assert parse_warning_bulletin(bulletin(message, warning_type)) == {
        "summary": "MINOR FLOODING AT EXAMPLE TOWN",
        "warning_number": 2,
        "details": "Water levels are rising.\nExample River:\nMore information.",
        "safety_advice": "Safety information.",
        "next_issue": "Tomorrow.",
    }


def test_explicit_summary_overrides_flood_lead():
    message = (
        '<h2>Flood Warning</h2><p>Introductory text.</p>'
        '<h3>Summary</h3><p>Explicit summary.</p>'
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
        ("<p>Summary:</p><h3>Weather Situation:</h3><p>A trough.</p>", {"weather_situation": "A trough."}),
        ("<h3>Summary</h3><p>  </p><h3>Next Issue</h3><p>Tomorrow.</p>", {"next_issue": "Tomorrow."}),
        ("<p>Weather Situation:</p><p>Safety Advice: Stay safe.</p>", {"safety_advice": "Stay safe."}),
        ("<p>Summary: First.</p><p>Summary: Second.</p>", {"summary": "First."}),
        ("<h3>Weather Situation</h3><p>First.</p><p>Second.</p>", {"weather_situation": "First."}),
        ("<h2>Severe Weather Warning</h2><p>A trough is present.</p>", {}),
        ("<p>Weather Situation: A trough.</p>", {"weather_situation": "A trough."}),
        ("<p>Summary: A &amp; B&nbsp;are <em>likely</em>.</p>", {"summary": "A & B are likely."}),
        ("<p>Summary: Wind &lt; 50 km/h.</p>", {"summary": "Wind < 50 km/h."}),
        ("<p>Summary: A <a href='https://example.invalid'>storm</a>.</p>", {"summary": "A storm.", "reference_links": [{"title": "storm", "url": "https://example.invalid"}]}),
        ("<p>Summary: A storm.<img src='data:image/png;base64,AAAA'></p>", {"summary": "A storm."}),
        ("<script>Summary: Fake.</script><style>Weather Situation: Fake.</style><p>Summary: Real.</p>", {"summary": "Real."}),
        ("<table><tr><td><p>Summary: Not a bulletin.</p></td></tr></table>", {}),
        ("<svg><text>Summary: Not a bulletin.</text></svg>", {}),
        ("<p>Summary: &lt;img src='example'&gt;</p>", {}),
        ("<p>Summary: data:image/png;base64,AAAA</p>", {}),
        ("<!-- Summary: Hidden. --><p>Weather Situation: Visible.</p>", {"weather_situation": "Visible."}),
        ("<html><h1>Access denied</h1><p>Request blocked.</p></html>", {}),
        ("<p>Summary:</p>", {}),
        ("<p>Summary: Incomplete paragraph", {"summary": "Incomplete paragraph"}),
    ],
)
def test_optional_fields_and_plain_text_safety(message, expected):
    assert parse_warning_bulletin(bulletin(message)) == expected


@pytest.mark.parametrize(
    "payload",
    [None, 123, [], "text", {}, {"data": None}, {"data": []}, {"data": {}},
     {"data": {"message": None}}, {"data": {"message": 1}},
     {"data": {"message": []}}, {"data": {"message": ""}},
     {"data": {"message": "  \n  "}}],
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


def test_extended_sections_and_reference_links():
    message = (
        '<h2>Severe Weather Warning</h2>'
        '<p>Warning Number: 7</p><p>Summary: Wind expected.</p>'
        '<h3>Warning Details</h3><p>First paragraph.</p><p>Second paragraph.</p>'
        '<h3>Safety Advice</h3><p>Follow these instructions:</p>'
        '<ul><li>Stay indoors.</li><li>Keep away from windows.</li></ul>'
        '<h3>Next Issue</h3><p>Tomorrow morning.</p>'
        '<p>Validity Period: Until tomorrow evening.</p>'
        '<h3>Reference Links</h3>'
        '<a href="https://example.invalid/advice">More <b>advice</b></a>'
        '<a href="https://example.invalid/advice">Duplicate</a>'
        '<h3>Latest River Heights</h3><table><tr><td>99.0</td></tr></table>'
    )
    assert parse_warning_bulletin(bulletin(message)) == {
        "summary": "Wind expected.",
        "warning_number": 7,
        "details": "First paragraph.\nSecond paragraph.",
        "safety_advice": "Follow these instructions:\nStay indoors.\nKeep away from windows.",
        "next_issue": "Tomorrow morning.",
        "validity_period": "Until tomorrow evening.",
        "reference_links": [{"title": "More advice", "url": "https://example.invalid/advice"}],
    }


@pytest.mark.parametrize("label", ["Warning Details", "Details", "Safety Advice", "Flood Safety Advice", "Next Issue", "Validity Period", "Validity", "Valid for"])
def test_missing_extended_values_are_omitted(label):
    assert parse_warning_bulletin(bulletin(f"<h3>{label}:</h3><h3>Unrelated</h3><p>Not this field.</p>")) == {}


@pytest.mark.parametrize("number", ["-1", "3.5", "three", "1 of 3", "", "1234567890"])
def test_invalid_warning_numbers_are_omitted(number):
    assert parse_warning_bulletin(bulletin(f"Warning Number: {number}")) == {}


def test_plain_text_extended_fields():
    assert parse_warning_bulletin(bulletin("Warning Number: 12\nDetails: First.\nSecond.\nSafety Advice: Stay safe.\nNext Issue: Tomorrow.\nValidity: Until Friday.")) == {
        "warning_number": 12, "details": "First.\nSecond.",
        "safety_advice": "Stay safe.", "next_issue": "Tomorrow.", "validity_period": "Until Friday.",
    }


@pytest.mark.parametrize("separator", ["<table><tr><td>99</td></tr></table>", "<hr>", "<script>Hidden</script>", "<h3>Unknown heading</h3>"])
def test_extended_section_stops_at_boundary(separator):
    message = f"<h3>Details</h3><p>Keep.</p>{separator}<p>Do not include.</p>"
    assert parse_warning_bulletin(bulletin(message)) == {"details": "Keep."}


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html;base64,AAAA", "https://example.invalid/data:image/png;base64,AAAA", "//example.invalid", "/relative", "https://user@example.invalid", "https://example.invalid:9999", "https://example.invalid:bad", "https://example.invalid/a b", "https://example.invalid\\evil", "https://[bad", "ftp://example.invalid"])
def test_unsafe_reference_links_omitted(url):
    assert parse_warning_bulletin(bulletin(f'<p><a href="{url}">Reference</a></p>')) == {}


def test_hidden_links_and_image_links_without_text_ignored():
    message = ('<table><a href="https://example.invalid/a">Hidden table</a></table>'
               '<script><a href="https://example.invalid/b">Hidden script</a></script>'
               '<a href="https://example.invalid/image"><img src="image.png"></a>')
    assert parse_warning_bulletin(bulletin(message)) == {}


@pytest.mark.parametrize("url", ["https://www.bom.gov.au/warning/flood-warning/IDQ00000", "https://bom.gov.au/warning/flood-warning/IDQ00000/"])
def test_explicit_matching_warning_url(url):
    payload = bulletin("Summary: Test.")
    payload["data"]["warning_url"] = url
    assert parse_warning_bulletin(payload) == {"summary": "Test.", "warning_url": url}


@pytest.mark.parametrize("url", ["https://www.bom.gov.au/warning/flood-warning/IDQ00001", "https://bom.gov.au.example.invalid/warning/flood-warning/IDQ00000", "http://www.bom.gov.au/warning/flood-warning/IDQ00000", "https://www.bom.gov.au/qld/warnings/", "https://www.bom.gov.au/warning/flood-warning/IDQ00000?redirect=example.invalid", "https://api.weather.bom.gov.au/v1/warnings/TEST_IDQ00000"])
def test_no_guessing_warning_url(url):
    payload = bulletin("Summary: Test.")
    payload["data"]["warning_url"] = url
    assert parse_warning_bulletin(payload) == {"summary": "Test."}


def test_warning_url_from_matching_anchor():
    url = "https://www.bom.gov.au/warning/flood-warning/IDQ00000"
    payload = bulletin(f'<a href="{url}">Full bulletin</a>')
    assert parse_warning_bulletin(payload) == {"warning_url": url, "reference_links": [{"title": "Full bulletin", "url": url}]}


def test_explicit_details_override_flood_fallback():
    message = ('<h2>Flood Warning</h2><p>Summary lead.</p><p>Other content.</p>'
               '<h3>Details</h3><p>Explicit details.</p>')
    assert parse_warning_bulletin(bulletin(message, "flood_warning")) == {"summary": "Summary lead.", "details": "Explicit details."}
