"""Offline core warning parsing tests using synthetic V2 details only."""

import importlib.util
from copy import deepcopy
from pathlib import Path

import pytest

# Import the real module without executing the HA integration package initializer.
PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components/bureau_of_meteorology/PyBoM/warning_parser.py"
)
spec = importlib.util.spec_from_file_location("bom_warning_parser_under_test", PATH)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
parse_warning_details = module.parse_warning_details


def details(*sections, warning_type="WST", **warning_fields):
    """Construct a synthetic details envelope with the documented shape."""
    return {
        "ref": {"product": {"number": "IDQ00000"}, "type": warning_type},
        "meta": {"issue_datetime_utc": "2026-01-01T00:00:00Z"},
        "warning": {"id": "IDQ00000", "info": list(sections), **warning_fields},
    }


def test_storm_partial_cancellation_and_parent_section():
    payload = details(
        {
            "phase": "REN",
            "severity_code": "STD",
            "is_hazard": "true",
            "summary": "<p>Storms near Example Town.</p>",
            "situation": "A trough is present.",
            "link_image": "/products/IDQ00001",
        },
        {
            "phase": "CAN",
            "severity_code": "CAN",
            "is_hazard": "true",
            "summary": "Storms have eased near Other Town.",
            "situation": "A trough is present.",
        },
        {"is_hazard": "false", "summary": "<p>Monitor conditions.</p>"},
        issue_type="Update",
    )
    original = deepcopy(payload)
    assert parse_warning_details(payload) == {
        "summary": "Storms near Example Town.\n\n"
        "Storms have eased near Other Town.\n\nMonitor conditions.",
        "weather_situation": "A trough is present.",
    }
    assert payload == original


def test_marine_repeated_indices_and_non_hazard_summary():
    payload = details(
        {
            "is_hazard": "false",
            "summary": "<p>Marine outlook.</p><p>Check local forecasts.</p>"
            "<p>Conditions may change.</p><p>Use caution.</p>",
        },
        {"index": "1", "summary": "Gales today in Example Coast."},
        {"index": "2", "summary": "Strong winds today near Example Bay."},
        {"index": "1", "summary": "Gales tomorrow in Example Coast."},
        {"index": "2", "summary": "Strong winds tomorrow near Example Bay."},
        warning_type="WMS",
    )
    assert parse_warning_details(payload) == {
        "summary": "Marine outlook.\n\nCheck local forecasts.\n\n"
        "Conditions may change.\n\nUse caution.\n\n"
        "Gales today in Example Coast.\n\nStrong winds today near Example Bay.\n\n"
        "Gales tomorrow in Example Coast.\n\nStrong winds tomorrow near Example Bay."
    }


def test_final_flood_only_extracts_explicit_core_fields():
    payload = details(
        {"phase": "FIN", "summary": "Final warning for Example River."},
        {"situation": "River levels are falling."},
        {"flood_status": "Below minor", "prediction": "Further falls expected."},
        {"river_site_obs": [{"height_m": "1.20"}]},
        {"river_site_obs": [{"height_m": "0.20"}]},
        warning_type="WFL",
        issue_type="Update",
        advice="Not a core field.",
    )
    assert parse_warning_details(payload) == {
        "summary": "Final warning for Example River.",
        "weather_situation": "River levels are falling.",
    }


def test_heatwave_non_hazard_narrative_and_mixed_cancellation():
    payload = details(
        {"is_hazard": "false", "summary": "Heat continues in Example District."},
        {
            "is_hazard": "true",
            "phase": "CAN",
            "summary": "Heat has eased in Other District.",
            "situation": "<p>A hot air mass persists.</p>",
        },
        warning_type="WHW",
        onset_datetime_utc="2026-01-03T00:00:00Z",
        expires_datetime_utc="2026-01-02T00:00:00Z",
    )
    assert parse_warning_details(payload) == {
        "summary": "Heat continues in Example District.\n\n"
        "Heat has eased in Other District.",
        "weather_situation": "A hot air mass persists.",
    }


@pytest.mark.parametrize("warning_type", ["WFW", "WSG", "WOW", "UNKNOWN", None])
def test_other_types_are_not_filtered(warning_type):
    assert parse_warning_details(
        details({"summary": "Example text."}, warning_type=warning_type)
    ) == {"summary": "Example text."}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (" First  line.\r\n\r\n Second line. ", "First line.\n\nSecond line."),
        ("A &amp; B&nbsp;C &#176;", "A & B C °"),
        ("5 < 10 and 10 > 5", "5 < 10 and 10 > 5"),
        (
            "<p>First <b>bold</b> line.</p>\n<p>Second.</p>",
            "First bold line.\n\nSecond.",
        ),
        ("<p>First<br>Second<br/>Third</p>", "First\nSecond\nThird"),
        ("<p>First<p>Second", "First\n\nSecond"),
        ("<div>First\n  line.</div><div>Second.</div>", "First line.\n\nSecond."),
        ("<ul><li>First</li><li>Second</li></ul>", "First\nSecond"),
        ("First\n\n<b>Second</b>", "First\n\nSecond"),
        ("<p>A <a href='https://example.invalid'>link</a>.</p>", "A link."),
        ("<p>A<!-- hidden --> B</p>", "A B"),
        ("<?hidden secret?><p>Visible</p>", "Visible"),
        ("<p>A</p><script>alert(1)</script><style>x{}</style><p>B</p>", "A\n\nB"),
        ("<template><template>hidden</template>hidden</template>Visible", "Visible"),
        ("<svg><text>hidden</text></svg><p>Visible</p>", "Visible"),
        ("<p>Visible</p><script>hidden", "Visible"),
        ("<img src='data:image/png;base64,EXAMPLE' alt='hidden'>Visible", "Visible"),
    ],
)
def test_normalisation(source, expected):
    assert parse_warning_details(details({"summary": source})) == {"summary": expected}


def test_normalised_duplicates_removed_per_field_only():
    payload = details(
        {"summary": "<p>A &amp; B</p>", "situation": "A & B"},
        {"summary": " A & B ", "situation": "Different situation."},
        {"summary": "A & B tomorrow."},
        {"summary": "A & B"},
    )
    assert parse_warning_details(payload) == {
        "summary": "A & B\n\nA & B tomorrow.",
        "weather_situation": "A & B\n\nDifferent situation.",
    }


def test_repeat_within_distinct_text_is_not_removed():
    assert parse_warning_details(
        details({"summary": "A\n\nA"}, {"summary": "A\n\nB"})
    ) == {"summary": "A\n\nA\n\nA\n\nB"}


@pytest.mark.parametrize(
    "value",
    [
        None,
        0,
        True,
        [],
        {},
        "",
        " \n ",
        "<p></p>",
        "<script>hidden</script>",
        '<img src="data:image/png;base64,EXAMPLE',
        "&lt;script&gt;hidden&lt;/script&gt;",
    ],
)
def test_unusable_field_does_not_discard_other_text(value):
    assert parse_warning_details(
        details({"summary": value, "situation": "Usable."})
    ) == {"weather_situation": "Usable."}


@pytest.mark.parametrize("sections", [(), ({},), ({"for_text": "Not a summary"},)])
def test_valid_no_core_content(sections):
    assert parse_warning_details(details(*sections)) == {}


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "not JSON",
        {},
        {"warnings": []},
        {"data": {"message": "Legacy response"}},
        {"ref": {}, "meta": {}, "warning": None},
        {"ref": [], "meta": {}, "warning": {"info": []}},
        {"ref": {}, "meta": None, "warning": {"info": []}},
        {"ref": {}, "meta": {}, "warning": {}},
        {"ref": {}, "meta": {}, "warning": {"info": None}},
        {"ref": {}, "meta": {}, "warning": {"info": {}}},
        details(None),
        details({"summary": "Good"}, "invalid section"),
    ],
)
def test_invalid_envelope_or_section_is_not_valid_empty(payload):
    with pytest.raises(ValueError, match="Invalid warning details"):
        parse_warning_details(payload)


def test_malformed_html_declaration_isolated_to_field():
    result = parse_warning_details(
        details({"summary": "<![bogus]>Text", "situation": "Usable."})
    )
    # HTMLParser versions differ in their recovery from malformed declarations.
    assert result["weather_situation"] == "Usable."
    assert result.get("summary") in {None, "Text"}


def test_html_parser_error_isolated_to_field(monkeypatch):
    original_feed = module._WarningTextParser.feed

    def feed(parser, value):
        if value == "<p>Broken</p>":
            raise AssertionError("Malformed declaration")
        original_feed(parser, value)

    monkeypatch.setattr(module._WarningTextParser, "feed", feed)
    assert parse_warning_details(
        details({"summary": "<p>Broken</p>", "situation": "<p>Usable.</p>"})
    ) == {"weather_situation": "Usable."}


def test_each_parse_returns_independent_output():
    payload = details({"summary": "Original."})
    first = parse_warning_details(payload)
    first["summary"] = "Modified."
    assert parse_warning_details(payload) == {"summary": "Original."}
