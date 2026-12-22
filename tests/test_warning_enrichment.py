"""Offline tests for per-entry warning enrichment and its production wiring."""

import asyncio
import json
import sys
from copy import deepcopy
from datetime import UTC, datetime
from email.utils import formatdate
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, call

import aiohttp
import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM import warning_enrichment
from PyBoM.warning_details_api import WarningDetailsApiError, fetch_warning_details
from PyBoM.warning_enrichment import WarningEnrichment
from PyBoM.warning_mapper import map_warning_list

ISSUE = "2026-01-01T00:00:00Z"
UPDATED = "2026-01-01T00:01:00Z"
PRODUCT = "IDQ00000"
OTHER = "IDQ00001"
THIRD = "IDQ00002"


class Clock:
    """Advance both wall and monotonic time without real waiting."""

    def __init__(self):
        self.elapsed = 0.0

    def monotonic(self):
        return self.elapsed

    def wall_time(self):
        return datetime(2026, 1, 1, tzinfo=UTC).timestamp() + self.elapsed

    def advance(self, seconds):
        self.elapsed += seconds


def warning(product_id=PRODUCT, issue=ISSUE, **fields):
    return {
        "id": product_id,
        "type": "WST",
        "issue_datetime_utc": issue,
        "severity_code": ["STD", "CAN"],
        "title": "Synthetic warning",
        **fields,
    }


def snapshot(*warnings):
    return map_warning_list({"warnings": list(warnings)}, timestamp=lambda: "fixed")


def with_status(base, status):
    return {
        **base,
        "data": [{**item, "enrichment_status": status} for item in base["data"]],
    }


def details(product_id=PRODUCT, issue=ISSUE, text="Example summary"):
    return {
        "ref": {"product": {"number": product_id}},
        "meta": {"issue_datetime_utc": issue},
        "warning": {
            "id": product_id,
            "info": [
                {"is_hazard": "false", "summary": text, "situation": "Example trough"}
            ],
        },
    }


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def fetcher():
    return AsyncMock(side_effect=lambda product_id: details(product_id))


@pytest.fixture
def enrichment(fetcher, clock):
    return WarningEnrichment(
        fetcher, enabled=True, monotonic=clock.monotonic, wall_time=clock.wall_time
    )


@pytest.mark.asyncio
async def test_disabled_by_default_and_freshness_is_explicit(fetcher, enrichment):
    base = snapshot(warning())
    disabled = WarningEnrichment(fetcher)
    assert await disabled.enrich(base, fresh=True) == base
    assert await enrichment.enrich(base) == base
    assert await enrichment.enrich(base, fresh=False) == base
    fetcher.assert_not_awaited()


@pytest.mark.asyncio
async def test_cache_unchanged_revision_and_copy_isolation(enrichment, fetcher):
    base = snapshot(warning())
    before = deepcopy(base)
    result = await enrichment.enrich(base, fresh=True)
    assert result["data"][0] == {
        **base["data"][0],
        "summary": "Example summary",
        "weather_situation": "Example trough",
        "enrichment_status": "complete",
    }
    assert result["metadata"] == base["metadata"]
    assert base == before
    result["data"][0]["summary"] = "modified"
    result["data"][0]["severity_code"].append("modified")
    result["metadata"]["modified"] = True
    equivalent = snapshot(warning(issue="2026-01-01T10:00:00+10:00"))
    second = await enrichment.enrich(equivalent, fresh=True)
    assert second["data"][0]["summary"] == "Example summary"
    assert second["data"][0]["enrichment_status"] == "complete"
    assert second["data"][0]["issue_time"] == "2026-01-01T10:00:00+10:00"
    assert second["data"][0]["severity_code"] == ["STD", "CAN"]
    assert base == before
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_base_fields_take_precedence(enrichment, fetcher):
    base = snapshot(warning(summary="base", weather_situation="source"))
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "complete")
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_changed_revision_never_reuses_previous_text(enrichment, fetcher):
    first = snapshot(warning())
    assert (await enrichment.enrich(first, fresh=True))["data"][0]["summary"]
    next_base = snapshot(warning(issue=UPDATED))
    # Details endpoint still returns the previous revision.
    assert await enrichment.enrich(next_base, fresh=True) == with_status(
        next_base, "unavailable"
    )
    assert fetcher.await_count == 2
    assert await enrichment.enrich(next_base, fresh=True) == with_status(
        next_base, "unavailable"
    )
    assert fetcher.await_count == 2


@pytest.mark.asyncio
async def test_changed_revision_fetches_new_content(enrichment, fetcher):
    await enrichment.enrich(snapshot(warning()), fresh=True)
    fetcher.side_effect = lambda product_id: details(product_id, UPDATED, "New text")
    updated = await enrichment.enrich(snapshot(warning(issue=UPDATED)), fresh=True)
    assert updated["data"][0]["summary"] == "New text"
    assert len(enrichment._entries) == 1
    assert fetcher.await_count == 2


@pytest.mark.asyncio
async def test_resolved_snapshot_prunes_cache_but_stale_empty_does_not(
    enrichment, fetcher
):
    base = snapshot(warning())
    await enrichment.enrich(base, fresh=True)
    assert await enrichment.enrich(snapshot(), fresh=False) == snapshot()
    assert await enrichment.enrich(base, fresh=False) == base
    await enrichment.enrich(base, fresh=True)
    fetcher.assert_awaited_once_with(PRODUCT)
    assert await enrichment.enrich(snapshot(), fresh=True) == snapshot()
    assert not enrichment._entries
    await enrichment.enrich(base, fresh=True)
    assert fetcher.await_count == 2


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"metadata": {}, "data": None},
        {"metadata": {}, "data": [{}]},
        {"metadata": [], "data": []},
    ],
)
@pytest.mark.asyncio
async def test_invalid_snapshot_does_not_fetch_or_prune(bad, enrichment, fetcher):
    base = snapshot(warning())
    await enrichment.enrich(base, fresh=True)
    assert await enrichment.enrich(bad, fresh=True) == bad
    await enrichment.enrich(base, fresh=True)
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_duplicate_ids_are_not_authoritative_for_enrichment(enrichment, fetcher):
    base = snapshot(warning())
    await enrichment.enrich(base, fresh=True)
    duplicate = snapshot(warning(OTHER), warning(OTHER, issue=UPDATED))
    assert await enrichment.enrich(duplicate, fresh=True) == with_status(
        duplicate, "unavailable"
    )
    await enrichment.enrich(base, fresh=True)
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_ineligible_or_expired_warnings_stay_in_base_list(enrichment, fetcher):
    base = snapshot(
        warning(expiry_time=ISSUE),
        warning(OTHER, issue=None),
        warning("legacy_id"),
        warning(THIRD, expiry_time="2026-01-02T00:00:00Z"),
    )
    result = await enrichment.enrich(base, fresh=True)
    assert result["data"][:3] == with_status(base, "not_applicable")["data"][:3]
    assert result["data"][3]["summary"] == "Example summary"
    assert len(result["data"]) == 4
    fetcher.assert_awaited_once_with(THIRD)


@pytest.mark.asyncio
async def test_expired_cached_revision_is_not_published(enrichment, fetcher, clock):
    base = snapshot(warning(expires_datetime_utc="2026-01-01T00:00:01Z"))
    await enrichment.enrich(base, fresh=True)
    clock.advance(1)
    assert await enrichment.enrich(base, fresh=True) == with_status(
        base, "not_applicable"
    )
    assert not enrichment._entries
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_valid_empty_content_is_cached(enrichment, fetcher):
    data = details()
    data["warning"]["info"] = []
    fetcher.side_effect = None
    fetcher.return_value = data
    base = snapshot(warning())
    for _ in range(2):
        assert await enrichment.enrich(base, fresh=True) == with_status(
            base, "unavailable"
        )
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.parametrize(
    "failure",
    [
        ValueError("bad json"),
        TypeError("not an object"),
        aiohttp.ClientConnectionError(),
        TimeoutError(),
        RuntimeError("unexpected"),
        WarningDetailsApiError(404, "https://example.invalid"),
        WarningDetailsApiError(500, "https://example.invalid"),
    ],
)
@pytest.mark.asyncio
async def test_failure_isolated_and_retried_only_after_cooldown(
    failure, enrichment, fetcher, clock
):
    def get(product_id):
        if product_id == PRODUCT:
            raise failure
        return details(product_id)

    fetcher.side_effect = get
    base = snapshot(warning(), warning(OTHER))
    result = await enrichment.enrich(base, fresh=True)
    assert result["data"][0] == with_status(base, "unavailable")["data"][0]
    assert result["data"][1]["summary"] == "Example summary"
    clock.advance(899)
    await enrichment.enrich(base, fresh=True)
    assert fetcher.await_count == 2
    clock.advance(1)
    fetcher.side_effect = lambda product_id: details(product_id)
    recovered = await enrichment.enrich(base, fresh=True)
    assert recovered["data"][0]["summary"] == "Example summary"
    assert recovered["data"][0]["enrichment_status"] == "complete"
    assert fetcher.await_args_list == [call(PRODUCT), call(OTHER), call(PRODUCT)]


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.asyncio
async def test_denial_sticky_for_entry_even_after_clear(
    status, enrichment, fetcher, clock
):
    fetcher.side_effect = WarningDetailsApiError(status, "https://example.invalid")
    base = snapshot(warning(), warning(OTHER))
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    await enrichment.enrich(snapshot(), fresh=True)
    clock.advance(100_000)
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    fetcher.assert_awaited_once_with(PRODUCT)
    assert enrichment._access_denied
    second = WarningEnrichment(
        fetcher, enabled=True, monotonic=clock.monotonic, wall_time=clock.wall_time
    )
    fetcher.side_effect = lambda product_id: details(product_id)
    assert (await second.enrich(base, fresh=True))["data"][0]["summary"]
    assert fetcher.await_count == 3


@pytest.mark.parametrize(
    ("status", "header", "delay"),
    [
        (429, "1800", 1800),
        (503, None, 900),
        (503, "10", 900),
        (429, "invalid", 900),
        (503, "date", 1800),
        (429, "naive-date", 1800),
    ],
)
@pytest.mark.asyncio
async def test_endpoint_backoff_survives_clear(
    status, header, delay, enrichment, fetcher, clock
):
    if header == "date":
        header = formatdate(clock.wall_time() + delay, usegmt=True)
    elif header == "naive-date":
        header = formatdate(clock.wall_time() + delay, usegmt=True).removesuffix(" GMT")
    fetcher.side_effect = WarningDetailsApiError(
        status, "https://example.invalid", retry_after=header
    )
    base = snapshot(warning(), warning(OTHER))
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    await enrichment.enrich(snapshot(), fresh=True)
    clock.advance(delay - 1)
    await enrichment.enrich(base, fresh=True)
    fetcher.assert_awaited_once_with(PRODUCT)
    clock.advance(1)
    fetcher.side_effect = lambda product_id: details(product_id)
    assert (await enrichment.enrich(base, fresh=True))["data"][1]["summary"]
    assert fetcher.await_count == 3


@pytest.mark.asyncio
async def test_huge_retry_after_never_retries_early(enrichment, fetcher, clock):
    fetcher.side_effect = WarningDetailsApiError(
        429, "https://example.invalid", retry_after="9" * 400
    )
    base = snapshot(warning())
    await enrichment.enrich(base, fresh=True)
    clock.advance(10**12)
    await enrichment.enrich(base, fresh=True)
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_round_robin_budget_and_cache_reuse(enrichment, fetcher):
    ids = [f"IDQ{i:05d}" for i in range(11)]
    base = snapshot(*(warning(product_id) for product_id in ids))
    for expected in (4, 8, 11, 11):
        result = await enrichment.enrich(base, fresh=True)
        assert sum("summary" in item for item in result["data"]) == expected
        assert (
            sum(item["enrichment_status"] == "complete" for item in result["data"])
            == expected
        )
        assert all(
            item["enrichment_status"] == "unavailable"
            for item in result["data"]
            if "summary" not in item
        )
        assert fetcher.await_count == expected
        assert [item["id"] for item in result["data"]] == ids
    assert fetcher.await_args_list == [call(product_id) for product_id in ids]


@pytest.mark.asyncio
async def test_cache_capacity_does_not_starve_later_ids(
    monkeypatch, enrichment, fetcher
):
    monkeypatch.setattr(warning_enrichment, "MAX_REVISIONS", 2)
    monkeypatch.setattr(warning_enrichment, "MAX_REQUESTS", 1)
    ids = [f"IDQ{i:05d}" for i in range(5)]
    base = snapshot(*(warning(product_id) for product_id in ids))
    for _ in ids:
        await enrichment.enrich(base, fresh=True)
        assert len(enrichment._entries) <= 2
    assert fetcher.await_args_list == [call(product_id) for product_id in ids]


@pytest.mark.asyncio
async def test_capacity_never_evicts_active_failure_cooldowns(
    monkeypatch, enrichment, fetcher, clock
):
    monkeypatch.setattr(warning_enrichment, "MAX_REVISIONS", 2)
    fetcher.side_effect = ValueError("failure")
    base = snapshot(warning(), warning(OTHER), warning(THIRD))
    for _ in range(3):
        assert await enrichment.enrich(base, fresh=True) == with_status(
            base, "unavailable"
        )
    assert fetcher.await_args_list == [call(PRODUCT), call(OTHER)]
    clock.advance(900)
    fetcher.side_effect = lambda product_id: details(product_id)
    await enrichment.enrich(base, fresh=True)
    assert fetcher.await_args_list[2] == call(THIRD)
    assert len(enrichment._entries) <= 2


@pytest.mark.asyncio
async def test_total_refresh_budget_stops_additional_requests(
    enrichment, fetcher, clock
):
    def get(product_id):
        clock.advance(21)
        return details(product_id)

    fetcher.side_effect = get
    base = snapshot(warning(), warning(OTHER))
    result = await enrichment.enrich(base, fresh=True)
    assert result["data"][0]["summary"]
    assert result["data"][1] == with_status(base, "unavailable")["data"][1]
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_actual_async_timeout_isolated(monkeypatch, enrichment, fetcher):
    monkeypatch.setattr(warning_enrichment, "REFRESH_TIMEOUT", 0.001)

    async def wait_forever(_product_id):
        await asyncio.Event().wait()

    fetcher.side_effect = wait_forever
    base = snapshot(warning())
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_cancelled_task_propagates_and_lock_releases(enrichment, fetcher):
    fetcher.side_effect = asyncio.CancelledError()
    base = snapshot(warning())
    with pytest.raises(asyncio.CancelledError):
        await enrichment.enrich(base, fresh=True)
    assert not enrichment._entries
    fetcher.side_effect = lambda product_id: details(product_id)
    assert (await enrichment.enrich(base, fresh=True))["data"][0]["summary"]


@pytest.mark.asyncio
async def test_concurrent_same_revision_fetches_once(enrichment, fetcher):
    base = snapshot(warning())
    first, second = await asyncio.gather(
        enrichment.enrich(base, fresh=True), enrichment.enrich(base, fresh=True)
    )
    assert first == second
    assert first is not second
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_parser_failure_and_oversize_are_not_successful_cache(
    enrichment, fetcher, clock, monkeypatch
):
    malformed = details()
    malformed["warning"]["info"] = [None]
    fetcher.side_effect = None
    fetcher.return_value = malformed
    base = snapshot(warning())
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    clock.advance(900)
    monkeypatch.setattr(warning_enrichment, "MAX_TEXT_CHARS", 1)
    fetcher.return_value = details()
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    clock.advance(900)
    monkeypatch.setattr(warning_enrichment, "MAX_TEXT_CHARS", 32768)
    assert (await enrichment.enrich(base, fresh=True))["data"][0]["summary"]
    assert fetcher.await_count == 3


@pytest.mark.asyncio
async def test_real_transport_mapper_parser_enrichment_wiring(clock):
    class Response:
        status = 200
        content_type = "application/json"
        content_length = None

        def __init__(self):
            self.headers = {}

        @property
        def content(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def iter_chunked(self, _size):
            yield json.dumps(details(text="<p>Example &amp; text.</p>")).encode()

    class Session:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return Response()

    session = Session()
    enrichment = WarningEnrichment(
        partial(fetch_warning_details, session),
        enabled=True,
        monotonic=clock.monotonic,
        wall_time=clock.wall_time,
    )
    base = snapshot(warning())
    result = await enrichment.enrich(base, fresh=True)
    assert result["data"][0]["summary"] == "Example & text."
    assert "phase" not in base["data"][0]
    assert "phase" not in result["data"][0]
    assert len(session.calls) == 1
    assert session.calls[0][0].endswith(f"/warnings/warning/{PRODUCT}")
    assert session.calls[0][1]["allow_redirects"] is False
    assert await enrichment.enrich(base, fresh=True) == result
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_expiry_during_fetch_skips_publication_and_later_expired_requests(
    enrichment, fetcher, clock
):
    def get(product_id):
        clock.advance(2)
        return details(product_id)

    fetcher.side_effect = get
    expiry = "2026-01-01T00:00:01Z"
    base = snapshot(
        warning(expires_datetime_utc=expiry),
        warning(OTHER, expires_datetime_utc=expiry),
    )
    assert await enrichment.enrich(base, fresh=True) == with_status(
        base, "not_applicable"
    )
    assert not enrichment._entries
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.parametrize("issue", [UPDATED, "2025-12-31T23:59:59Z"])
@pytest.mark.asyncio
async def test_revision_mismatch_rejected_then_recovered(
    issue, enrichment, fetcher, clock
):
    fetcher.side_effect = lambda product_id: details(product_id, issue)
    base = snapshot(warning())
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    clock.advance(900)
    fetcher.side_effect = lambda product_id: details(product_id)
    assert (await enrichment.enrich(base, fresh=True))["data"][0]["summary"]
    assert fetcher.await_count == 2


@pytest.mark.asyncio
async def test_summary_only_warning_enrichment_is_complete(enrichment, fetcher):
    data = details()
    data["warning"]["info"] = [{"summary": "Heatwave information"}]
    fetcher.side_effect = None
    fetcher.return_value = data
    base = snapshot(warning(type="WHW", area_summary=None, summary=None))
    expected = {
        **base["data"][0],
        "summary": "Heatwave information",
        "enrichment_status": "complete",
    }
    for _ in range(2):
        assert (await enrichment.enrich(base, fresh=True))["data"] == [expected]
    assert "summary" not in base["data"][0]
    assert "area_summary" not in base["data"][0]
    assert "weather_situation" not in expected
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_extended_structured_fields_are_cached_and_copied(enrichment, fetcher):
    payload = details()
    payload["ref"]["type"] = "WFL"
    payload["warning"]["instruction"] = "Read https://example.invalid/flood."
    payload["warning"]["info"].append(
        {
            "type": "WFL",
            "area": [{"geocode": [{"type": "aac:river_obs_site", "name": "Gauge"}]}],
            "river_site_obs": [
                {"height_m": "4.85", "height_change_tendency": "rising"}
            ],
        }
    )
    fetcher.side_effect = None
    fetcher.return_value = payload
    base = snapshot(warning(type="WFL"))
    first = (await enrichment.enrich(base, fresh=True))["data"][0]
    assert first["river_heights"] == [
        {"location": "Gauge", "height": 4.85, "unit": "m", "tendency": "rising"}
    ]
    assert first["reference_links"] == ["https://example.invalid/flood"]
    assert first["enrichment_status"] == "complete"
    first["river_heights"][0]["height"] = 0
    first["reference_links"].append("changed")
    second = (await enrichment.enrich(base, fresh=True))["data"][0]
    assert second["river_heights"][0]["height"] == 4.85
    assert second["reference_links"] == ["https://example.invalid/flood"]
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_structured_content_counts_toward_cache_budget(
    enrichment, fetcher, monkeypatch
):
    payload = details(text="")
    payload["warning"]["info"] = []
    payload["warning"]["advice"] = '<a href="https://example.invalid/a-long-link"></a>'
    fetcher.side_effect = None
    fetcher.return_value = payload
    monkeypatch.setattr(warning_enrichment, "MAX_TEXT_CHARS", 20)
    base = snapshot(warning())
    assert await enrichment.enrich(base, fresh=True) == with_status(base, "unavailable")
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_extended_fields_do_not_survive_changed_revision_failure(
    enrichment, fetcher
):
    payload = details()
    payload["warning"]["instruction"] = "See https://example.invalid/advice."
    payload["warning"]["next_issue"] = "Tomorrow"
    fetcher.side_effect = None
    fetcher.return_value = payload
    first = (await enrichment.enrich(snapshot(warning()), fresh=True))["data"][0]
    assert first["reference_links"] == ["https://example.invalid/advice"]
    assert first["next_issue"] == "Tomorrow"
    fetcher.side_effect = TimeoutError
    updated = snapshot(warning(issue=UPDATED))
    result = await enrichment.enrich(updated, fresh=True)
    assert result == with_status(updated, "unavailable")
    assert result["data"][0]["warning_url"] == first["warning_url"]


@pytest.mark.asyncio
async def test_flood_observations_are_optional_enrichment(enrichment, fetcher):
    payload = details()
    payload["ref"]["type"] = "WFL"
    payload["warning"]["info"] = [
        {
            "type": "WFL",
            "area": [{"geocode": [{"type": "aac:river_obs_site", "name": "Gauge"}]}],
            "river_site_obs": [{"height_m": "4.85"}],
        }
    ]
    fetcher.side_effect = None
    fetcher.return_value = payload
    base = snapshot(warning(type="WFL"))
    disabled = WarningEnrichment(fetcher)
    assert await disabled.enrich(base, fresh=True) == base
    assert "river_heights" not in base["data"][0]
    assert base["data"][0]["icon"] == "mdi:home-flood"
    fetcher.assert_not_awaited()

    expected = {
        **base["data"][0],
        "river_heights": [{"location": "Gauge", "height": 4.85, "unit": "m"}],
        "enrichment_status": "complete",
    }
    for _ in range(2):
        result = await enrichment.enrich(base, fresh=True)
        assert result["data"] == [expected]
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_image_metadata_published_without_image_caching(fetcher, clock):
    """The caching checkbox controls downloads, not the images attribute."""
    payload = details()
    payload["warning"]["info"][0]["link_image"] = "/products/IDQ21047"
    fetcher.return_value = payload
    fetcher.side_effect = None
    base = snapshot(warning())

    enrichment = WarningEnrichment(
        fetcher, enabled=True, monotonic=clock.monotonic, wall_time=clock.wall_time
    )
    result = await enrichment.enrich(base, fresh=True)
    image = result["data"][0]["images"][0]

    assert image == {
        "sequence": 1,
        "url": "https://api.bom.gov.au/apikey/v1/products/IDQ21047",
        "content_type": "image/png",
    }
    assert result["data"][0]["enrichment_status"] == "complete"
    assert "images" not in base["data"][0]
    fetcher.assert_awaited_once_with(PRODUCT)


@pytest.mark.asyncio
async def test_optional_image_cache_failure_preserves_metadata(fetcher, clock):
    """Storage errors must not roll back independently parsed warning details."""
    payload = details()
    payload["warning"]["info"][0]["link_image"] = "/products/IDQ21047"
    fetcher.return_value = payload
    fetcher.side_effect = None

    class BrokenCache:
        async def apply(self, _warnings, _revision):
            raise OSError("simulated storage outage")

    enrichment = WarningEnrichment(
        fetcher,
        enabled=True,
        image_cache=BrokenCache(),
        monotonic=clock.monotonic,
        wall_time=clock.wall_time,
    )
    result = await enrichment.enrich(snapshot(warning()), fresh=True)
    assert result["data"][0]["images"] == [
        {
            "sequence": 1,
            "url": "https://api.bom.gov.au/apikey/v1/products/IDQ21047",
            "content_type": "image/png",
        }
    ]
    assert result["data"][0]["enrichment_status"] == "complete"


@pytest.mark.asyncio
async def test_optional_image_cache_cancellation_propagates(fetcher, clock):
    class CancelledCache:
        async def apply(self, _warnings, _revision):
            raise asyncio.CancelledError

    enrichment = WarningEnrichment(
        fetcher,
        enabled=True,
        image_cache=CancelledCache(),
        monotonic=clock.monotonic,
        wall_time=clock.wall_time,
    )
    with pytest.raises(asyncio.CancelledError):
        await enrichment.enrich(snapshot(warning()), fresh=True)
