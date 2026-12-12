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
        "summary": "Storms near Example Town.\n"
        "Storms have eased near Other Town.\nMonitor conditions.",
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
        "summary": "Marine outlook.\nCheck local forecasts.\n"
        "Conditions may change.\nUse caution.\n"
        "Gales today in Example Coast.\nStrong winds today near Example Bay.\n"
        "Gales tomorrow in Example Coast.\nStrong winds tomorrow near Example Bay."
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
        "summary": "Heat continues in Example District.\n"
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
        (" First  line.\r\n\r\n Second line. ", "First line.\nSecond line."),
        ("A &amp; B&nbsp;C &#176;", "A & B C °"),
        ("5 < 10 and 10 > 5", "5 < 10 and 10 > 5"),
        (
            "<p>First <b>bold</b> line.</p>\n<p>Second.</p>",
            "First bold line.\nSecond.",
        ),
        ("<p>First<br>Second<br/>Third</p>", "First\nSecond\nThird"),
        ("<p>First<p>Second", "First\nSecond"),
        ("<div>First\n  line.</div><div>Second.</div>", "First line.\nSecond."),
        ("<ul><li>First</li><li>Second</li></ul>", "• First\n• Second"),
        ("First\n\n<b>Second</b>", "First\nSecond"),
        ("\n First\n\n\n \t\nSecond\r\n\r\nThird \n", "First\nSecond\nThird"),
        ("First\r\rSecond\u2028\u2029Third", "First\nSecond\nThird"),
        ("First\n&nbsp;\nSecond", "First\nSecond"),
        ("<p>First</p><p> </p><br><br><p>Second</p>", "First\nSecond"),
        ("<p>First\n\n\nSecond</p>", "First\nSecond"),
        ("<p>A <a href='https://example.invalid'>link</a>.</p>", "A link."),
        ("<p>A<!-- hidden --> B</p>", "A B"),
        ("<?hidden secret?><p>Visible</p>", "Visible"),
        ("<p>A</p><script>alert(1)</script><style>x{}</style><p>B</p>", "A\nB"),
        ("<template><template>hidden</template>hidden</template>Visible", "Visible"),
        ("<svg><text>hidden</text></svg><p>Visible</p>", "Visible"),
        ("<p>Visible</p><script>hidden", "Visible"),
        ("<img src='data:image/png;base64,EXAMPLE' alt='hidden'>Visible", "Visible"),
    ],
)
def test_normalisation(source, expected):
    assert parse_warning_details(details({"summary": source})) == {"summary": expected}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "<h3>Safety advice</h3><ul><li>Stay indoors.</li>"
                "<li>Drink water.</li></ul><p>Check conditions.</p>"
            ),
            "Safety advice\n• Stay indoors.\n• Drink water.\nCheck conditions.",
        ),
        (
            "<ol><li>First</li><li>Second</li></ol><ol><li>Again</li></ol>",
            "1. First\n2. Second\n1. Again",
        ),
        (
            ("<ol start='4'><li>Four</li><li value='7'>Seven</li><li>Eight</li></ol>"),
            "4. Four\n7. Seven\n8. Eight",
        ),
        (
            (
                "<ol reversed><li>Three<ul><li>Nested</li></ul></li>"
                "<li>Two</li><li>One</li></ol>"
            ),
            "3. Three\n    • Nested\n2. Two\n1. One",
        ),
        (
            (
                "<ol reversed start='5'><li>Five</li><li value='2'>Two</li>"
                "<li>One</li></ol>"
            ),
            "5. Five\n2. Two\n1. One",
        ),
        (
            ("<ol reversed><li>Three</li><li value='8'>Eight</li><li>Seven</li></ol>"),
            "3. Three\n8. Eight\n7. Seven",
        ),
        (
            (
                "<ul><li>Parent<ol><li>Child<ul><li>Grandchild</li></ul></li>"
                "<li>Second child</li></ol>Parent continuation.</li>"
                "<li>Next parent</li></ul>"
            ),
            (
                "• Parent\n    1. Child\n        • Grandchild\n"
                "    2. Second child\n  Parent continuation.\n• Next parent"
            ),
        ),
        (
            (
                "<ol><li><p>First paragraph</p><p>Second paragraph</p>"
                "<br><br>Last line</li><li><b>Next</b> item</li></ol>"
            ),
            "1. First paragraph\n   Second paragraph\n   Last line\n2. Next item",
        ),
        (
            (
                "<ul>\n  <li><p>A</p>\n    <ul><li>B</li></ul>\n  </li>"
                "\n  <li>C</li>\n</ul>"
            ),
            "• A\n    • B\n• C",
        ),
        (
            "<ul><li>One<li>Two</ul><ol reversed><li>Two<li>One",
            "• One\n• Two\n2. Two\n1. One",
        ),
        (
            (
                "<ol start='invalid'><li></li><li value='invalid'>Visible</li>"
                "<li> </li><li>Next</li></ol>"
            ),
            "2. Visible\n4. Next",
        ),
        (
            (
                "<ul><li>A<script>hidden</script><template><ol><li>Hidden</li>"
                "</ol></template></li><li>B</li></ul>"
            ),
            "• A\n• B",
        ),
        (
            "<ol><li><p>First</p><style>hidden</style><p>Second</p></li></ol>",
            "1. First\n   Second",
        ),
        (
            (
                "Heading\n\n- First\n\n    - Child\n\n"
                "        1. Grandchild\n      Child continuation\n"
                "  Parent continuation\n\n- Second\n\n  Ordinary text\n"
                "Conclusion"
            ),
            (
                "Heading\n- First\n    - Child\n        1. Grandchild\n"
                "      Child continuation\n  Parent continuation\n- Second\n"
                "  Ordinary text\nConclusion"
            ),
        ),
        (
            "1)   First\r\n\r\n\t•   Nested\r\n\r\n2) Second",
            "1) First\n    • Nested\n2) Second",
        ),
        (
            "<b>Heading</b>\n- First\n\n    - <i>Nested</i>\n- Second",
            "Heading\n- First\n    - Nested\n- Second",
        ),
        (
            "<p>Heading</p><p>- First<br>    - Nested<br><br>- Second</p>",
            "Heading\n- First\n    - Nested\n- Second",
        ),
        (
            "<ol start='99999999999999999999'><li>First</li></ol>",
            "1. First",
        ),
    ],
)
def test_list_structure_and_single_line_spacing(source, expected):
    payload = details({"summary": source, "situation": source})
    original = deepcopy(payload)
    assert parse_warning_details(payload) == {
        "summary": expected,
        "weather_situation": expected,
    }
    assert payload == original


def test_list_structure_preserved_across_distinct_sections():
    payload = details(
        {"summary": "<ol><li>First<ul><li>Nested</li></ul></li></ol>"},
        {"summary": "1. First\n\n    • Nested"},
        {"summary": "1. First\n• Nested"},
    )
    assert parse_warning_details(payload) == {
        "summary": "1. First\n    • Nested\n1. First\n• Nested"
    }


def test_empty_html_list_does_not_create_content():
    payload = details({"summary": "<ul><li> </li><li><br></li></ul>"})
    assert parse_warning_details(payload) == {}


def test_normalised_duplicates_removed_per_field_only():
    payload = details(
        {"summary": "<p>A &amp; B</p>", "situation": "A & B"},
        {"summary": " A & B ", "situation": "Different situation."},
        {"summary": "A & B tomorrow."},
        {"summary": "A & B"},
    )
    assert parse_warning_details(payload) == {
        "summary": "A & B\nA & B tomorrow.",
        "weather_situation": "A & B\nDifferent situation.",
    }


def test_blank_line_variants_deduplicated_across_sections():
    payload = details(
        {"summary": "First\n\nSecond", "situation": "A\r\n\r\nB"},
        {"summary": "<p>First</p><p>Second</p>", "situation": "A\nB"},
        {"summary": "Third", "situation": "C\n\nD"},
    )
    original = deepcopy(payload)
    assert parse_warning_details(payload) == {
        "summary": "First\nSecond\nThird",
        "weather_situation": "A\nB\nC\nD",
    }
    assert payload == original


def test_repeat_within_distinct_text_is_not_removed():
    assert parse_warning_details(
        details({"summary": "A\n\nA"}, {"summary": "A\n\nB"})
    ) == {"summary": "A\nA\nA\nB"}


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
        "\n\n \t\r\n",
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
