"""Offline end-to-end enrichment regressions using the production collector."""

import asyncio
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warning_replay import (
    BULLETIN_URL,
    DETAIL_EXPECTED,
    DETAIL_MESSAGE,
    DETAIL_SINGLE,
    DETAIL_WARNING,
    ENRICHMENT_SCENARIOS,
    FLOOD,
    FLOOD_DETAIL,
    FLOOD_ENRICHED,
    RIVER_EXPECTED,
    RIVER_MESSAGE,
    SINGLE,
    STORM,
    STORM_DETAIL,
    Frame,
    ReplayClock,
    ReplaySession,
    bulletin,
    enriched,
    legacy,
    replay,
)

from custom_components.bureau_of_meteorology.PyBoM import (
    collector as collector_module,
)
from custom_components.bureau_of_meteorology.PyBoM import (
    warning_enrichment,
)
from custom_components.bureau_of_meteorology.PyBoM.warning_bulletin import (
    BulletinResult,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ENRICHMENT_SCENARIOS)
async def test_enrichment_replay(scenario):
    """Use real collector, fetcher and parser with an offline transport."""
    _, results = await replay(scenario)
    assert all(result["passed"] for result in results), results


@pytest.mark.asyncio
async def test_default_collector_never_requests_bulletins():
    """HA creates a collector with no enrichment opt-in."""
    collector = collector_module.Collector(-12.463763, 130.844398)
    session = ReplaySession(Frame(SINGLE, SINGLE), first=True)
    with patch.object(collector_module.aiohttp, "ClientSession", session.open):
        await collector.async_update()
    assert collector.warnings_data == SINGLE
    assert collector.last_update_success
    assert not session.pending and not session.errors
    assert len(session.requests) == 5


@pytest.mark.asyncio
async def test_existing_fields_and_raw_payload_are_preserved():
    """Do not overwrite fields present in the source warning."""
    warning = {**FLOOD, "summary": "Existing source text", "extra": {"a": [1]}}
    original = legacy(warning)
    expected = legacy(enriched(warning))
    original_before = deepcopy(original)
    session = ReplaySession(Frame(original, expected, bulletins=(FLOOD_DETAIL,)), False)
    session.pending = session.pending[-1:]
    output = await warning_enrichment.async_enrich_warnings(
        session, original, ReplayClock().cache()
    )
    assert output == expected
    assert original == original_before
    assert output["data"][0]["extra"] is not warning["extra"]
    assert session.requests == [BULLETIN_URL + FLOOD["id"]]


@pytest.mark.asyncio
async def test_missing_and_invalid_identity_do_not_request_bulletins():
    """Preserve unsupported entries and reject unverifiable warning IDs/revisions."""
    missing_id = {"title": "Missing ID"}
    invalid_id = {**FLOOD, "id": "../../bad"}
    missing_revision = {"id": "TEST_MISSING_REVISION"}
    original = legacy(missing_id, invalid_id, missing_revision, None, "bad entry")
    expected = legacy(
        enriched(missing_id, "not_applicable"),
        enriched(invalid_id, "unavailable"),
        enriched(missing_revision, "unavailable"),
        None,
        "bad entry",
    )
    session = ReplaySession(Frame(original, expected), False)
    session.pending.clear()
    assert (
        await warning_enrichment.async_enrich_warnings(
            session, original, ReplayClock().cache()
        )
        == expected
    )
    assert not session.requests


@pytest.mark.asyncio
async def test_unexpected_parser_error_does_not_remove_warnings(monkeypatch):
    """Unexpected parser exceptions affect only one warning, not the refresh."""
    original = legacy(FLOOD, STORM)
    expected = legacy(enriched(FLOOD, "unavailable"), enriched(STORM, summary="OK"))
    session = ReplaySession(
        Frame(original, expected, bulletins=(FLOOD_DETAIL, STORM_DETAIL)), True
    )
    collector = collector_module.Collector(-12.463763, 130.844398)
    collector._warning_enrichment_enabled = True
    collector._warning_bulletin_cache = ReplayClock().cache()
    calls = iter([ValueError("Synthetic parser failure"), {"summary": "OK"}])

    def parse(_payload):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(warning_enrichment, "parse_warning_bulletin", parse)
    with patch.object(collector_module.aiohttp, "ClientSession", session.open):
        await collector.async_update()
    assert collector.warnings_data == expected
    assert collector.last_update_success
    assert collector._cache["warnings"]["data"] == original
    assert not session.pending and not session.errors


@pytest.mark.asyncio
async def test_cancellation_propagates(monkeypatch):
    """Cancellation is never converted to an unavailable bulletin."""
    fetch = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", fetch)
    session = ReplaySession(Frame(SINGLE, SINGLE), True)
    collector = collector_module.Collector(-12.463763, 130.844398)
    collector._warning_enrichment_enabled = True
    collector._warning_bulletin_cache = ReplayClock().cache()
    with (
        patch.object(collector_module.aiohttp, "ClientSession", session.open),
        pytest.raises(asyncio.CancelledError),
    ):
        await collector.async_update()
    assert collector.warnings_data == SINGLE
    assert collector._cache["warnings"]["data"] == SINGLE
    fetch.assert_awaited_once_with(FLOOD["id"])


@pytest.mark.asyncio
async def test_mismatched_bulletin_revision_is_not_attached():
    """An issue time is required in the bulletin as well as the warning list."""
    warning_id, payload, status, headers = FLOOD_DETAIL
    payload = deepcopy(payload)
    del payload["data"]["issue_time"]
    session = ReplaySession(
        Frame(SINGLE, SINGLE, bulletins=((warning_id, payload, status, headers),)),
        False,
    )
    session.pending = session.pending[-1:]
    output = await warning_enrichment.async_enrich_warnings(
        session, SINGLE, ReplayClock().cache()
    )
    assert output == legacy(enriched(FLOOD, "unavailable"))
    assert output != legacy(FLOOD_ENRICHED)
    assert not session.pending and not session.errors


@pytest.mark.asyncio
async def test_nested_reference_links_are_isolated_from_cache(monkeypatch):
    """Mutating returned list objects cannot affect future warning refreshes."""
    cache = ReplayClock().cache()
    payload = bulletin(DETAIL_WARNING, DETAIL_MESSAGE)
    result = warning_enrichment.BulletinStatus.SUCCESS

    fetch = AsyncMock(return_value=BulletinResult(result, payload=payload))
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", fetch)
    first = await warning_enrichment.async_enrich_warnings(None, DETAIL_SINGLE, cache)
    assert first == DETAIL_EXPECTED
    first["data"][0]["reference_links"][0]["title"] = "Mutated"
    first["data"][0]["reference_links"].clear()
    second = await warning_enrichment.async_enrich_warnings(None, DETAIL_SINGLE, cache)
    assert second == DETAIL_EXPECTED
    assert fetch.await_count == 1


@pytest.mark.asyncio
async def test_existing_extended_fields_take_precedence(monkeypatch):
    """Preserve source warning fields, even when a bulletin supplies alternatives."""

    fetch = AsyncMock(
        return_value=BulletinResult(
            warning_enrichment.BulletinStatus.SUCCESS,
            payload=bulletin(DETAIL_WARNING, DETAIL_MESSAGE),
        )
    )
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", fetch)
    original = deepcopy(DETAIL_SINGLE)
    original["data"][0]["warning_number"] = 12
    original["data"][0]["reference_links"] = [
        {"title": "Original", "url": "https://example.invalid"}
    ]
    expected = deepcopy(DETAIL_EXPECTED)
    expected["data"][0].update(original["data"][0])
    actual = await warning_enrichment.async_enrich_warnings(
        None, original, ReplayClock().cache()
    )
    assert actual == expected
    assert (
        actual["data"][0]["reference_links"]
        is not original["data"][0]["reference_links"]
    )


@pytest.mark.asyncio
async def test_nested_river_observations_are_isolated_from_cache(monkeypatch):
    """A consumer cannot change cached gauge readings through returned attributes."""
    cache = ReplayClock().cache()
    payload = bulletin(DETAIL_WARNING, RIVER_MESSAGE)
    fetch = AsyncMock(
        return_value=BulletinResult(
            warning_enrichment.BulletinStatus.SUCCESS, payload=payload
        )
    )
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", fetch)
    first = await warning_enrichment.async_enrich_warnings(None, DETAIL_SINGLE, cache)
    assert first == RIVER_EXPECTED
    first["data"][0]["river_heights"][0]["height"] = 99.0
    first["data"][0]["river_heights"].clear()
    second = await warning_enrichment.async_enrich_warnings(None, DETAIL_SINGLE, cache)
    assert second == RIVER_EXPECTED
    assert fetch.await_count == 1
