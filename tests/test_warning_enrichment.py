"""Verify warning enrichment without network requests."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.bureau_of_meteorology.PyBoM import warning_enrichment as module
from custom_components.bureau_of_meteorology.PyBoM.warning_bulletin import (
    WarningBulletinError,
)
from custom_components.bureau_of_meteorology.PyBoM.warning_enrichment import (
    WarningEnricher,
)


def warning(warning_id="A", **changes):
    """Return synthetic list metadata."""
    return {"id": warning_id, "issue_time": "2026-12-01T00:00:00Z", **changes}


def detail(warning_id):
    """Return normalized bulletin fields."""
    return {
        "issue_time": None,
        "summary": f"Bulletin {warning_id}",
    }


@pytest.fixture
def fetch(monkeypatch):
    """Mock the individual bulletin client."""
    client = AsyncMock(side_effect=lambda session, warning_id: detail(warning_id))
    monkeypatch.setattr(module, "async_get_warning_bulletin", client)
    return client


@pytest.mark.asyncio
async def test_empty_list_and_prune(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    assert await enricher.async_enrich(session, {"data": []}) == {"data": []}
    fetch.assert_not_awaited()
    await enricher.async_enrich(session, {"data": [warning()]})
    await enricher.async_enrich(session, {"data": []})
    await enricher.async_enrich(session, {"data": [warning()]})
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_multiple_warnings_order_metadata_and_no_mutation(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    payload = {"metadata": {"timestamp": "test"}, "data": [warning("B"), warning("A")]}
    result = await enricher.async_enrich(session, payload)
    assert result["metadata"] == payload["metadata"]
    assert [item["id"] for item in result["data"]] == ["B", "A"]
    assert [item["summary"] for item in result["data"]] == ["Bulletin B", "Bulletin A"]
    assert "summary" not in payload["data"][0]
    assert fetch.await_count == 2
    assert await enricher.async_enrich(session, payload) == result
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_only_new_or_changed_warning_retrieved(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    await enricher.async_enrich(session, {"data": [warning("A"), warning("B")]})
    await enricher.async_enrich(
        session, {"data": [warning("A"), warning("B", title="Changed"), warning("C")]}
    )
    assert [call.args[1] for call in fetch.await_args_list] == ["A", "B", "B", "C"]


@pytest.mark.asyncio
async def test_updated_issue_time_refreshes(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    await enricher.async_enrich(session, {"data": [warning()]})
    await enricher.async_enrich(
        session, {"data": [warning(issue_time="2026-12-01T01:00:00Z")]}
    )
    assert fetch.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"phase": "cancelled"},
        {"phase": "expired"},
        {"expiry_time": "2000-01-01T00:00:00Z"},
    ],
)
async def test_inactive_preserved_but_not_fetched_and_cache_pruned(fetch, changes):
    enricher = WarningEnricher()
    session = MagicMock()
    await enricher.async_enrich(session, {"data": [warning()]})
    inactive = warning(**changes)
    result = await enricher.async_enrich(session, {"data": [inactive]})
    assert all(result["data"][0][key] == value for key, value in inactive.items())
    assert result["data"][0] == {**inactive, "enrichment_status": "not_applicable"}
    assert fetch.await_count == 1
    await enricher.async_enrich(session, {"data": [warning()]})
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_partial_failure_retries_only_failed_warning(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    fetch.side_effect = [WarningBulletinError("HTTP 500"), detail("B"), detail("A")]
    payload = {"data": [warning("A"), warning("B")]}
    result = await enricher.async_enrich(session, payload)
    assert result["data"][0] == {**warning("A"), "enrichment_status": "unavailable"}
    assert result["data"][1] == {
        **warning("B"),
        "enrichment_status": "complete",
        "summary": "Bulletin B",
    }
    result = await enricher.async_enrich(session, payload)
    assert result["data"][0] == {
        **warning("A"),
        "enrichment_status": "complete",
        "summary": "Bulletin A",
    }
    assert fetch.await_count == 3


@pytest.mark.asyncio
async def test_failed_revision_does_not_publish_old_summary(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    await enricher.async_enrich(session, {"data": [warning()]})
    fetch.side_effect = WarningBulletinError("HTTP 500")
    result = await enricher.async_enrich(
        session, {"data": [warning(title="New revision")]}
    )
    assert result["data"][0] == {
        **warning(title="New revision"),
        "enrichment_status": "unavailable",
    }


@pytest.mark.asyncio
async def test_preserve_existing_fields_and_deduplicate(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    original = warning(summary="List summary")
    result = await enricher.async_enrich(session, {"data": [original, original]})
    assert len(result["data"]) == 2
    assert result["data"][0]["summary"] == "List summary"
    fetch.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload", [{}, {"data": None}, {"data": {}}, {"data": [None]}]
)
async def test_invalid_list_does_not_prune_cache(fetch, payload):
    enricher = WarningEnricher()
    session = MagicMock()
    valid = {"data": [warning()]}
    await enricher.async_enrich(session, valid)
    assert await enricher.async_enrich(session, payload) == payload
    await enricher.async_enrich(session, valid)
    fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_concurrency_bound(monkeypatch):
    current = peak = 0

    async def retrieve(session, warning_id):
        nonlocal current, peak
        current += 1
        peak = max(peak, current)
        await asyncio.sleep(0)
        current -= 1
        return detail(warning_id)

    monkeypatch.setattr(module, "async_get_warning_bulletin", retrieve)
    result = await WarningEnricher().async_enrich(
        MagicMock(), {"data": [warning(str(i)) for i in range(12)]}
    )
    assert len(result["data"]) == 12
    assert peak == 3


@pytest.mark.asyncio
async def test_unversioned_entries_refresh_after_ttl(fetch, monkeypatch):
    monkeypatch.setattr(module, "monotonic", lambda: 0)
    enricher = WarningEnricher()
    session = MagicMock()
    payload = {"data": [warning(issue_time=None)]}
    await enricher.async_enrich(session, payload)
    await enricher.async_enrich(session, payload)
    fetch.assert_awaited_once()
    monkeypatch.setattr(module, "monotonic", lambda: 301)
    await enricher.async_enrich(session, payload)
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_cancelled_refresh_propagates_and_leaves_cache_unchanged(fetch):
    enricher = WarningEnricher()
    session = MagicMock()
    payload = {"data": [warning()]}
    await enricher.async_enrich(session, payload)
    fetch.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await enricher.async_enrich(session, {"data": [warning("B")]})
    await enricher.async_enrich(session, payload)
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_success_with_no_optional_fields_is_complete(fetch):
    fetch.side_effect = None
    fetch.return_value = {"issue_time": None}
    enricher = WarningEnricher()
    session = MagicMock()
    payload = {"data": [warning()]}
    result = await enricher.async_enrich(session, payload)
    assert result["data"][0] == {**warning(), "enrichment_status": "complete"}
    assert await enricher.async_enrich(session, payload) == result
    fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_all_populated_fields_and_no_images(fetch):
    fetch.side_effect = None
    fetch.return_value = {
        **detail("A"),
        "weather_situation": "Hot.",
        "warning_url": "https://www.bom.gov.au/warning/example",
    }
    result = await WarningEnricher().async_enrich(MagicMock(), {"data": [warning()]})
    assert result["data"][0] == {
        **warning(),
        "enrichment_status": "complete",
        "summary": "Bulletin A",
        "weather_situation": "Hot.",
        "warning_url": "https://www.bom.gov.au/warning/example",
    }


@pytest.mark.asyncio
async def test_missing_id_preserves_original_warning(fetch):
    original = {"title": "No identifier"}
    result = await WarningEnricher().async_enrich(MagicMock(), {"data": [original]})
    assert result["data"][0] == {**original, "enrichment_status": "unavailable"}
    fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_revision_mismatch_retries_until_matching(fetch):
    fetch.side_effect = [
        {**detail("A"), "issue_time": "2026-12-01T01:00:00Z"},
        {**detail("A"), "issue_time": "2026-12-01T00:00:00+00:00"},
    ]
    enricher = WarningEnricher()
    session = MagicMock()
    payload = {"data": [warning()]}
    assert (await enricher.async_enrich(session, payload))["data"][0] == {
        **warning(),
        "enrichment_status": "unavailable",
    }
    assert (await enricher.async_enrich(session, payload))["data"][0][
        "summary"
    ] == "Bulletin A"
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_final_phase_is_not_automatically_cancelled(fetch):
    result = await WarningEnricher().async_enrich(
        MagicMock(), {"data": [warning(phase="final")]}
    )
    assert result["data"][0]["phase"] == "final"
    assert result["data"][0]["summary"] == "Bulletin A"


@pytest.mark.asyncio
async def test_actual_parser_to_enrichment_contract(monkeypatch):
    from custom_components.bureau_of_meteorology.PyBoM.warning_bulletin import (
        parse_warning_bulletin,
    )

    async def retrieve(session, warning_id):
        return parse_warning_bulletin(
            {
                "data": {
                    "id": warning_id,
                    "type": "heatwave_warning",
                    "message": '<h3>Valid for Friday</h3><p>Severe Heatwave Warning for: District</p><p>Heatwave Situation for day one</p><img src="data:image/png;base64,AAAA"><h3>Weather Situation</h3><p>Hot.</p>',
                }
            },
            warning_id,
        )

    monkeypatch.setattr(module, "async_get_warning_bulletin", retrieve)
    result = await WarningEnricher().async_enrich(
        MagicMock(), {"data": [warning("A"), warning("B")]}
    )
    for item in result["data"]:
        assert (
            item["summary"]
            == "Valid for Friday\n\nSevere Heatwave Warning for: District"
        )
        assert item["weather_situation"] == "Hot."
        assert item["enrichment_status"] == "complete"
        assert "images" not in item
        assert "image_url" not in item
        assert "warning_url" not in item
        assert "AAAA" not in repr(item)
