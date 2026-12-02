"""Regression coverage for bulletin request scheduling and cache lifecycle."""

import asyncio
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warning_replay import (
    CACHE_SCENARIOS,
    ENRICHED_SINGLE,
    FLOOD,
    FLOOD_DETAIL,
    SINGLE,
    ReplayClock,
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
    BulletinStatus,
)
from custom_components.bureau_of_meteorology.PyBoM.warning_cache import (
    FAILURE_COOLDOWN,
    is_expired,
    retry_delay,
    warning_revision,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", CACHE_SCENARIOS)
async def test_cache_replay(scenario):
    """Exercise the actual collector across refreshes and exact request counts."""
    collector, results = await replay(scenario)
    assert all(result["passed"] for result in results), results
    if scenario == "cache-expired":
        assert not collector._warning_bulletin_cache.fields
        assert not collector._warning_bulletin_cache.retry_at
    if scenario == "cache-revision-invalidation":
        assert set(collector._warning_bulletin_cache.fields) == {warning_revision(FLOOD)}


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, 900), ("", 900), ("bad", 900), ("-1", 900), ("1.5", 900),
        ("0", 900), ("120", 900), ("1800", 1800), (" 3600 ", 3600),
        ("Thu, 01 Jan 2026 00:30:00 GMT", 1800),
        ("Wed, 31 Dec 2025 23:59:59 GMT", 900),
        ("9" * 400, float("inf")),
    ],
)
def test_retry_after(header, expected):
    assert retry_delay(header, ReplayClock().wall_time()) == expected


@pytest.mark.parametrize(
    ("expiry", "expected"),
    [(None, False), ("bad", False), ("2025-12-31T23:59:00", False),
     ("2026-01-01T00:00:00Z", True), ("2026-01-01T10:00:00+10:00", True),
     ("2026-01-01T00:00:01Z", False)],
)
def test_expiry(expiry, expected):
    assert is_expired({"expiry_time": expiry}, ReplayClock().wall_time()) is expected


@pytest.mark.asyncio
async def test_concurrent_enrichment_only_fetches_once(monkeypatch):
    """Two callers on the same collector share a lock and revision cache."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def fetch(_warning_id):
        started.set()
        await release.wait()
        return BulletinResult(BulletinStatus.SUCCESS, payload=FLOOD_DETAIL[1])

    mock = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", mock)
    cache = ReplayClock().cache()
    first = asyncio.create_task(warning_enrichment.async_enrich_warnings(None, SINGLE, cache))
    await asyncio.wait_for(started.wait(), timeout=1)
    second = asyncio.create_task(warning_enrichment.async_enrich_warnings(None, SINGLE, cache))
    await asyncio.sleep(0)
    assert mock.await_count == 1
    release.set()
    assert await asyncio.gather(first, second) == [ENRICHED_SINGLE, ENRICHED_SINGLE]
    mock.assert_awaited_once_with(FLOOD["id"])


@pytest.mark.asyncio
async def test_cancellation_releases_lock_without_caching(monkeypatch):
    cache = ReplayClock().cache()
    mock = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", mock)
    with pytest.raises(asyncio.CancelledError):
        await warning_enrichment.async_enrich_warnings(None, SINGLE, cache)
    assert not cache.lock.locked()
    assert not cache.fields and not cache.retry_at
    mock.side_effect = None
    mock.return_value = BulletinResult(BulletinStatus.SUCCESS, payload=FLOOD_DETAIL[1])
    assert await warning_enrichment.async_enrich_warnings(None, SINGLE, cache) == ENRICHED_SINGLE


@pytest.mark.asyncio
async def test_cache_does_not_mutate_source_or_returned_payload(monkeypatch):
    cache = ReplayClock().cache()
    fetch = AsyncMock(return_value=BulletinResult(BulletinStatus.SUCCESS, payload=FLOOD_DETAIL[1]))
    monkeypatch.setattr(warning_enrichment.WarningBulletinFetcher, "async_fetch", fetch)
    original = deepcopy(SINGLE)
    output = await warning_enrichment.async_enrich_warnings(None, original, cache)
    output["data"][0]["summary"] = "mutated"
    assert original == SINGLE
    assert await warning_enrichment.async_enrich_warnings(None, original, cache) == ENRICHED_SINGLE
    assert fetch.await_count == 1


def test_reload_resets_per_collector_state():
    clock = ReplayClock()
    first = clock.cache()
    revision = warning_revision(FLOOD)
    first.store(revision, {"summary": "test"})
    first.failed(revision, BulletinResult(BulletinStatus.ACCESS_DENIED))
    fresh = clock.cache()
    assert not fresh.fields and not fresh.retry_at
    assert not fresh.access_denied and fresh.can_request(revision)
    assert not first.can_request(revision)


def test_prune_removes_failure_state_but_retains_global_cooldown():
    clock = ReplayClock()
    cache = clock.cache()
    revision = warning_revision(FLOOD)
    cache.failed(revision, BulletinResult(BulletinStatus.RATE_LIMITED))
    cache.prune(set())
    assert not cache.retry_at
    assert not cache.can_request(revision)
    clock.elapsed = FAILURE_COOLDOWN
    assert cache.can_request(revision)


@pytest.mark.asyncio
async def test_concurrent_collector_refreshes_do_not_overlap(monkeypatch):
    """Preserve HA throttling and serialise any admitted enriched refreshes."""
    collector = collector_module.Collector(-12.463763, 130.844398)
    collector._warning_enrichment_enabled = True
    started = asyncio.Event()
    release = asyncio.Event()
    active = 0
    peak = 0

    async def refresh():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        started.set()
        try:
            await release.wait()
        finally:
            active -= 1

    monkeypatch.setattr(collector, "_async_refresh", refresh)
    first = asyncio.create_task(collector.async_update(no_throttle=True))
    await asyncio.wait_for(started.wait(), timeout=1)
    second = asyncio.create_task(collector.async_update(no_throttle=True))
    await asyncio.sleep(0)
    assert peak == 1
    release.set()
    await asyncio.gather(first, second)
    assert peak == 1 and active == 0
    assert not collector._warning_refresh_lock.locked()


def test_store_copies_nested_reference_links():
    cache = ReplayClock().cache()
    revision = warning_revision(FLOOD)
    fields = {"reference_links": [{"title": "Original", "url": "https://example.invalid"}]}
    expected = deepcopy(fields)
    cache.store(revision, fields)
    fields["reference_links"][0]["title"] = "Changed"
    fields["reference_links"].clear()
    assert cache.fields[revision] == expected
