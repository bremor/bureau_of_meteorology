"""Regression tests for structured river gauge observations."""

import sys
from pathlib import Path

import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM.warning_parser import parse_warning_bulletin
from PyBoM.warning_river_heights import parse_river_heights

HEADERS = (
    "<tr><th>Location</th><th>Height of River (m)</th>"
    "<th>Tendency</th><th>Date/Time of Observation</th></tr>"
)
TIME = "10:56 AM SUN 09/10/22"
ROW = f"<tr><td>Example River at Town</td><td>4.25</td><td>Rising</td><td>{TIME}</td></tr>"
EXPECTED = {
    "location": "Example River at Town",
    "height": 4.25,
    "unit": "m",
    "tendency": "rising",
    "observation_time": TIME,
}


def table(rows=ROW, headers=HEADERS):
    """Use synthetic content with the repository's documented table structure."""
    return f"<table><thead>{headers}</thead><tbody>{rows}</tbody></table>"


def bulletin(message, warning_type="flood_warning"):
    return {"data": {"type": warning_type, "message": message}}


@pytest.mark.parametrize("warning_type", ["flood_warning", "flood_watch"])
def test_documented_layout(warning_type):
    message = (
        "<h3>Summary:</h3><p>Flooding continues.</p><h3>Latest River Heights:</h3>"
        + table()
    )
    assert parse_warning_bulletin(bulletin(message, warning_type)) == {
        "summary": "Flooding continues.",
        "river_heights": [EXPECTED],
    }


def test_unrelated_warning_type():
    assert parse_warning_bulletin(bulletin(table(), "marine_wind_warning")) == {}


def test_unrelated_tables_and_multiple_observations():
    other = table(headers=HEADERS.replace("Height of River (m)", "Rainfall (mm)"))
    second = (
        ROW.replace("Town", "Bridge")
        .replace("4.25", "-0.12")
        .replace("Rising", "Falling")
    )
    assert parse_river_heights(other + table(ROW + second)) == [
        EXPECTED,
        {
            **EXPECTED,
            "location": "Example River at Bridge",
            "height": -0.12,
            "tendency": "falling",
        },
    ]


@pytest.mark.parametrize(
    "height", ["", "-", "N/A", "NaN", "inf", "4.2m", "4,25", "<b>bad</b>", "9" * 400]
)
def test_invalid_height_does_not_drop_other_rows(height):
    assert parse_river_heights(table(ROW.replace("4.25", height) + ROW)) == [EXPECTED]


@pytest.mark.parametrize("height", ["0", "0.0", "-1.2", "+4.25", "04.25"])
def test_valid_numeric_heights(height):
    assert parse_river_heights(table(ROW.replace("4.25", height))) == [
        {**EXPECTED, "height": float(height)},
    ]


@pytest.mark.parametrize(
    "location", ["", "N/A", "&lt;script&gt;", "data:image/png;base64,abc"]
)
def test_invalid_location(location):
    assert (
        parse_river_heights(table(ROW.replace("Example River at Town", location))) == []
    )


@pytest.mark.parametrize("tendency", ["", "-", "Unknown", "N/A", "Unexpected"])
def test_missing_tendency(tendency):
    expected = {key: value for key, value in EXPECTED.items() if key != "tendency"}
    assert parse_river_heights(table(ROW.replace("Rising", tendency))) == [expected]


@pytest.mark.parametrize("time", ["", "-", "N/A", "&lt;script&gt;"])
def test_missing_observation_time(time):
    expected = {
        key: value for key, value in EXPECTED.items() if key != "observation_time"
    }
    assert parse_river_heights(table(ROW.replace(TIME, time))) == [expected]


@pytest.mark.parametrize("tendency", ["RISING", "Falling", "steady"])
def test_tendency_normalisation(tendency):
    assert parse_river_heights(table(ROW.replace("Rising", tendency))) == [
        {**EXPECTED, "tendency": tendency.lower()},
    ]


def test_reordered_columns_and_inline_markup():
    headers = (
        "<tr><th>Tendency</th><th> Date/Time of Observation </th>"
        "<th>HEIGHT OF RIVER (m)</th><th>Location</th></tr>"
    )
    row = (
        f"<tr><td> Rising </td><td>{TIME}</td><td><b>4.25</b></td>"
        "<td>Example River<br>at&nbsp;Town</td></tr>"
    )
    assert parse_river_heights(table(row, headers)) == [EXPECTED]


@pytest.mark.parametrize(
    "headers",
    [
        HEADERS.replace("(m)", "(cm)"),
        HEADERS.replace("(m)", ""),
        HEADERS.replace("<th>Tendency</th>", ""),
        HEADERS.replace("Tendency", "Location"),
        HEADERS.replace("<th>", "<td>").replace("</th>", "</td>"),
    ],
)
def test_unverified_table_schema_ignored(headers):
    assert parse_river_heights(table(headers=headers)) == []


@pytest.mark.parametrize(
    "row",
    [
        ROW.replace("<td>Rising</td>", ""),
        ROW.replace("<td>Rising</td>", "<td>Rising</td><td>extra</td>"),
        ROW.replace("<td>Rising</td>", '<td colspan="2">Rising</td>'),
        ROW.replace("<td>Rising</td>", '<td rowspan="2">Rising</td>'),
        ROW.replace("4.25</td>", "4.25"),
        ROW.replace("</tr>", ""),
        ROW.replace("4.25", "4.25<table><tr><td>1</td></tr></table>"),
    ],
)
def test_malformed_rows_do_not_drop_valid_rows(row):
    assert parse_river_heights(table(row + ROW)) == [EXPECTED]


def test_ignored_content_and_unclosed_table():
    assert parse_river_heights(f"<template>{table()}</template>") == []
    assert parse_river_heights(f"<noscript>{table()}</noscript>") == []
    assert parse_river_heights(table().replace("</table>", "")) == []
    assert parse_river_heights(
        table(ROW.replace("4.25", "<script>99</script>4.25"))
    ) == [EXPECTED]


def test_missing_observations_do_not_create_empty_attribute():
    message = "<p>Summary: Flooding continues.</p>" + table(ROW.replace("4.25", "N/A"))
    assert parse_warning_bulletin(bulletin(message)) == {
        "summary": "Flooding continues."
    }


def test_invalid_replacement_header_does_not_reuse_previous_columns():
    malformed_header = HEADERS.replace(
        "<th>Location</th>", '<th colspan="2">Location</th>'
    )
    assert parse_river_heights(table(ROW + malformed_header + ROW)) == [EXPECTED]


CURRENT_HEADERS = (
    "<tr><th>Location</th><th>River Height</th>"
    "<th>Tendency</th><th>Time of Observation</th></tr>"
)


@pytest.mark.parametrize("height", ["4.25 m", "4.25&nbsp;m", "4.25\u00a0m"])
def test_current_layout(height):
    """Support the observed live schema using synthetic readings."""
    row = ROW.replace("4.25", height).replace(
        TIME, "10:56&nbsp;AM&nbsp;SUN&nbsp;09/10/22"
    )
    message = "<h3>Latest River Heights:</h3>" + table(row, CURRENT_HEADERS)
    assert parse_warning_bulletin(bulletin(message)) == {"river_heights": [EXPECTED]}


@pytest.mark.parametrize(
    "height",
    [
        "4.25",
        "4.25 cm",
        "4.25 mm",
        "4.25 ft",
        "4.25m",
        "NaN m",
        "N/A",
        "9" * 400 + " m",
    ],
)
def test_current_layout_requires_explicit_metres(height):
    row = ROW.replace("4.25", height)
    valid = ROW.replace("4.25", "4.25 m")
    assert parse_river_heights(table(row + valid, CURRENT_HEADERS)) == [EXPECTED]


def test_current_layout_reordered_columns():
    headers = (
        "<tr><th>Time of Observation</th><th>Tendency</th>"
        "<th>River Height</th><th>Location</th></tr>"
    )
    row = f"<tr><td>{TIME}</td><td>Rising</td><td>4.25 m</td><td>Example River at Town</td></tr>"
    assert parse_river_heights(table(row, headers)) == [EXPECTED]


def test_units_do_not_leak_between_tables_or_replacement_headers():
    assert parse_river_heights(table() + table(headers=CURRENT_HEADERS)) == [EXPECTED]
    assert parse_river_heights(table(ROW + CURRENT_HEADERS + ROW)) == [EXPECTED]
    assert parse_river_heights(table(ROW + HEADERS + ROW, CURRENT_HEADERS)) == [
        EXPECTED
    ]
