"""Test bulletin parsing with synthetic HTML based on observed BOM structures."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.bureau_of_meteorology.PyBoM.warning_bulletin import (
    WARNING_DETAIL_TIMEOUT,
    WARNING_DETAIL_URL,
    WarningBulletinError,
    async_get_warning_bulletin,
    parse_warning_bulletin,
)

WARNING_ID = "IDQ20835"


def payload(kind="flood_warning", message="<h3>Summary</h3><p>Example.</p>", **extra):
    return {"data": {"id": WARNING_ID, "type": kind, "message": message, **extra}}


def parse(kind, message):
    return parse_warning_bulletin(payload(kind, message), WARNING_ID)


def test_flood_summary_multiple_paragraphs():
    result = parse("flood_warning", """
        <h2>Flood Warning</h2><h3>at Example</h3><p class="date">Issued at noon</p>
        <p>Flood Warning Number: 5</p><p>MINOR FLOODING</p><p>Rainfall &amp; rises.</p>
        <h3>River location:</h3><p>River details</p><h3>Safety Advice:</h3><p>Advice</p>
        <h3>Latest River Heights:</h3><table><tr><td>2 m</td></tr></table>
    """)
    assert result["summary"] == "MINOR FLOODING\n\nRainfall & rises."
    assert "weather_situation" not in result
    assert "images" not in result


def test_marine_retains_multiple_periods_and_cancellations():
    result = parse("marine_wind_warning", """
        <p class="date">Issued today</p><h3 class="warning">Wednesday</h3>
        <p><b>Strong Wind Warning</b> for:<br/>Example Coast</p>
        <p><b>Cancellation</b> for Other Coast</p><h3 class="warning">Thursday</h3>
        <p>Strong Wind Warning for New Coast</p><p class="dt">Next issue</p>
        <p class="notice">Check the latest forecast</p>
    """)
    assert result["summary"] == ("Wednesday\n\nStrong Wind Warning for: Example Coast"
        "\n\nCancellation for Other Coast\n\nThursday\n\nStrong Wind Warning for New Coast")
    assert "weather_situation" not in result


def test_fire_weather_situation_excludes_boilerplate():
    result = parse("fire_weather_warning", """
        <p class="dt">Safety information</p><ul><li>Advice</li></ul>
        <h3 class="day">Wednesday:</h3><p><b>Extreme Fire Danger</b><br/>Example District</p>
        <h3>Weather Situation:</h3><p class="plane">Hot and dry.</p>
        <p class="sl">For information on preparing for bushfires</p><p class="dt">Next issue</p>
    """)
    assert result["summary"] == "Wednesday:\n\nExtreme Fire Danger Example District"
    assert result["weather_situation"] == "Hot and dry."


def test_heatwave_ignores_images_and_retains_severities():
    html = """<h3>Valid for Wednesday to Friday</h3>
        <p><b>Extreme Heatwave Warning for: </b>District A</p>
        <p><b>Severe Heatwave Warning for: </b>District B</p>"""
    for day in range(4):
        html += f'<p><b>Heatwave Situation for day {day}</b></p><p><img src="data:image/png;base64,AAAA" alt=""/></p>'
    html += "<h3>Safety Advice</h3><p>Advice</p><h3>Weather Situation</h3><p>Hot.<br/>Dry.</p><p>The next heatwave warning will be issued tomorrow</p>"
    result = parse("heatwave_warning", html)
    assert result["summary"] == ("Valid for Wednesday to Friday\n\nExtreme Heatwave Warning for: District A"
        "\n\nSevere Heatwave Warning for: District B")
    assert result["weather_situation"] == "Hot. Dry."
    assert "images" not in result
    assert "image_url" not in result
    assert "AAAA" not in repr(result)
    assert "bulletin_text" not in result


def test_unknown_type_only_explicit_sections():
    result = parse("unverified_warning", "<p>Unclassified text</p><h3>Weather Situation</h3><p>Rain.</p><h3>Safety Advice</h3><p>Advice</p>")
    assert "summary" not in result
    assert result["weather_situation"] == "Rain."


def test_explicit_summary_and_bom_url():
    result = parse_warning_bulletin(payload("unknown", "<h3>Warning Summary:</h3><p>Summary.</p>", warning_url="https://www.bom.gov.au/warning/example"), WARNING_ID)
    assert result["summary"] == "Summary."
    assert result["warning_url"] == "https://www.bom.gov.au/warning/example"


@pytest.mark.parametrize("source", ["https://www.bom.gov.au/map.png", "data:image/png;base64,AAAA", "javascript:alert(1)"])
def test_images_are_ignored(source):
    result = parse("unknown", f'<h3>Summary</h3><p>Before <img src="{source}" alt="Map">after.</p>')
    assert result == {"issue_time": None, "summary": "Before after."}


@pytest.mark.parametrize("url", [None, "", "http://bom.gov.au/warning", "https://bom.gov.au.example.com/warning", "https://user@bom.gov.au/warning", "https://bom.gov.au:bad/warning", "/warning/example"])
def test_missing_or_invalid_warning_url_is_omitted(url):
    result = parse_warning_bulletin(payload(warning_url=url), WARNING_ID)
    assert "warning_url" not in result


def test_empty_optional_sections_are_omitted():
    result = parse("unknown", "<h3>Summary</h3><p> </p><h3>Weather Situation</h3><p> </p>")
    assert result == {"issue_time": None}


def test_script_and_style_are_not_extracted():
    result = parse("unknown", '<h3>Summary</h3><p>Safe<script>bad()</script><style>bad</style> text</p>')
    assert result["summary"] == "Safe text"


def test_legacy_array_exact_id():
    first = {"id": "OTHER", "message": "wrong"}
    target = payload()["data"]
    assert parse_warning_bulletin({"data": [first, target]}, WARNING_ID)["summary"] == "Example."


@pytest.mark.parametrize("bad", [None, {}, {"data": {}}, {"data": []}, {"data": [{"id": "OTHER"}]}, {"data": [{"id": WARNING_ID}, {"id": WARNING_ID}]}, {"data": {"id": WARNING_ID, "message": None}}, {"data": {"id": WARNING_ID, "message": " "}}])
def test_invalid_response(bad):
    with pytest.raises(WarningBulletinError):
        parse_warning_bulletin(bad, WARNING_ID)


def session_for(data=None, status=200):
    session = MagicMock(spec=aiohttp.ClientSession)
    response = AsyncMock()
    response.status = status
    response.json.return_value = data
    session.get.return_value.__aenter__.return_value = response
    return session, response


@pytest.mark.asyncio
async def test_http_uses_existing_session():
    session, _ = session_for(payload(issue_time="2026-12-01T00:00:00Z"))
    result = await async_get_warning_bulletin(session, WARNING_ID)
    assert result["issue_time"] == "2026-12-01T00:00:00Z"
    session.get.assert_called_once_with(WARNING_DETAIL_URL + WARNING_ID,
        timeout=WARNING_DETAIL_TIMEOUT, headers={"Accept": "application/json"}, allow_redirects=False)
    session.close.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 404, 429, 500])
async def test_http_failure(status):
    session, response = session_for(status=status)
    with pytest.raises(WarningBulletinError, match=str(status)):
        await async_get_warning_bulletin(session, WARNING_ID)
    response.json.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [aiohttp.ClientConnectionError(), TimeoutError(), ValueError()])
async def test_request_failure(error):
    session, response = session_for()
    response.json.side_effect = error
    with pytest.raises(WarningBulletinError):
        await async_get_warning_bulletin(session, WARNING_ID)


@pytest.mark.asyncio
async def test_cancellation_propagates():
    session, response = session_for()
    response.json.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await async_get_warning_bulletin(session, WARNING_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["", "../warning", "abc?x=1", "a/b", None])
async def test_invalid_id(invalid):
    session, _ = session_for()
    with pytest.raises(WarningBulletinError):
        await async_get_warning_bulletin(session, invalid)
    session.get.assert_not_called()


def test_parser_failure_is_a_bulletin_error(monkeypatch):
    from custom_components.bureau_of_meteorology.PyBoM import warning_bulletin

    monkeypatch.setattr(warning_bulletin._BulletinParser, "feed", MagicMock(side_effect=ValueError("invalid HTML")))
    with pytest.raises(WarningBulletinError, match="Invalid warning bulletin HTML"):
        parse("unknown", "<p>Example</p>")
