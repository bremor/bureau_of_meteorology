"""Offline tests for shared BoM warning validation, retry timing, and bounded reads."""

import asyncio
import math
import sys
from datetime import UTC, datetime
from email.utils import formatdate
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

PYBOM_ROOT = (
    Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
)
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM import warning_details_api, warning_enrichment, warning_images
from PyBoM.api_client import API_BASE
from PyBoM.warning_common import (
    WARNING_PRODUCT_ID_PATTERN,
    is_valid_warning_image_url,
    is_valid_warning_product_id,
    is_valid_warning_product_path,
    parse_retry_after_delay,
    read_bounded_response,
)
from PyBoM.warning_enrichment import WarningEnrichment
from PyBoM.warning_images import WarningImageCache
from PyBoM.warning_mapper import map_warning_list


class _Stream:
    def __init__(self, chunks):
        self._chunks = chunks

    async def iter_chunked(self, _size):
        for chunk in self._chunks:
            yield chunk


class _Response:
    def __init__(
        self,
        chunks,
        *,
        status=200,
        content_type="application/json",
        content_length=None,
        headers=None,
    ):
        self.status = status
        self.content_type = content_type
        self.content_length = content_length
        self.headers = headers or {"Content-Encoding": "identity"}
        self.content = _Stream(chunks)
        self.exited = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        self.exited = True
        return False


class _Session:
    def __init__(self, response):
        self.response = response

    def get(self, *_args, **_kwargs):
        return self.response


def test_product_id_path_and_url_validators_stay_distinct():
    valid_id = "IDQ21047"
    valid_path = f"/products/{valid_id}"
    valid_url = f"{API_BASE}{valid_path}"

    assert WARNING_PRODUCT_ID_PATTERN == r"ID[A-Z][0-9]{5}"
    assert is_valid_warning_product_id(valid_id)
    assert is_valid_warning_product_path(valid_path)
    assert is_valid_warning_image_url(valid_url, API_BASE)

    # Keep bare IDs, relative paths, and full URLs strictly separated.
    assert not is_valid_warning_product_id(valid_path)
    assert not is_valid_warning_product_id(valid_url)
    assert not is_valid_warning_product_path(valid_id)
    assert not is_valid_warning_product_path(valid_url)
    assert not is_valid_warning_image_url(valid_id, API_BASE)
    assert not is_valid_warning_image_url(valid_path, API_BASE)

    for bad_id in ("", "idq21047", "IDQ2104", "IDQ210478", "../IDQ21047", None, 123):
        assert not is_valid_warning_product_id(bad_id)

    for bad_path in (
        "",
        "/products/idq21047",
        "/products/IDQ21047/extra",
        "/warnings/warning/IDQ21047",
        None,
    ):
        assert not is_valid_warning_product_path(bad_path)

    for bad_url in (
        "http://api.bom.gov.au/apikey/v1/products/IDQ21047",
        "https://example.invalid/apikey/v1/products/IDQ21047",
        f"{valid_url}?x=1",
        f"{valid_url}#frag",
        f"{valid_url}/extra",
        None,
    ):
        assert not is_valid_warning_image_url(bad_url, API_BASE)


def test_parse_retry_after_delay_handles_numeric_overflow_dates_and_invalid():
    now = 1_767_000_000.0
    assert parse_retry_after_delay("30", now, minimum_seconds=60) == 60.0
    assert parse_retry_after_delay("120", now, minimum_seconds=60) == 120.0
    assert parse_retry_after_delay(" 120 ", now, minimum_seconds=60) == 120.0
    assert parse_retry_after_delay("9" * 500, now, minimum_seconds=60) == 60.0
    assert math.isinf(
        parse_retry_after_delay("9" * 500, now, minimum_seconds=60, allow_infinite=True)
    )
    assert (
        parse_retry_after_delay(
            formatdate(now + 1800, usegmt=True), now, minimum_seconds=60
        )
        == 1800.0
    )
    naive_future = datetime.fromtimestamp(now + 1200, tz=UTC).strftime(
        "%a, %d %b %Y %H:%M:%S"
    )
    assert parse_retry_after_delay(naive_future, now, minimum_seconds=60) == 1200.0
    assert (
        parse_retry_after_delay(
            formatdate(now - 600, usegmt=True), now, minimum_seconds=60
        )
        == 60.0
    )
    for bad in (None, "", "not-a-date", 120):
        assert parse_retry_after_delay(bad, now, minimum_seconds=60) == 60.0

    assert math.isinf(warning_enrichment._retry_delay("9" * 500, now))
    assert warning_images._retry_delay("9" * 500, now) == (
        warning_images.IMAGE_RETRY_COOLDOWN_SECONDS
    )
    assert warning_images._retry_delay("10", now) == (
        warning_images.IMAGE_RETRY_COOLDOWN_SECONDS
    )


@pytest.mark.asyncio
async def test_read_bounded_response_enforces_header_and_stream_limits():
    assert (
        await read_bounded_response(
            _Response([b"ab", b"cd"], content_length=4),
            max_bytes=4,
            size_error="too big",
        )
        == b"abcd"
    )
    with pytest.raises(ValueError, match="too big"):
        await read_bounded_response(
            _Response([b"a"], content_length=5),
            max_bytes=4,
            size_error="too big",
        )
    with pytest.raises(ValueError, match="too big"):
        await read_bounded_response(
            _Response([b"ab", b"cde"]),
            max_bytes=4,
            size_error="too big",
        )


@pytest.mark.asyncio
async def test_fetch_warning_image_enforces_max_image_bytes(monkeypatch):
    monkeypatch.setattr(warning_details_api, "MAX_IMAGE_BYTES", 8)
    oversized = _Response(
        [b"1234", b"56789"],
        content_type="image/png",
        headers={"Content-Encoding": "identity"},
    )
    with pytest.raises(ValueError, match="Image too large"):
        await warning_details_api.fetch_warning_image(
            _Session(oversized), f"{API_BASE}/products/IDQ21047"
        )
    assert oversized.exited


@pytest.mark.asyncio
async def test_enrichment_recovers_after_retry_after_cooldown_without_dropping_base():
    elapsed = [0.0]
    base_wall = datetime(2026, 1, 1, tzinfo=UTC).timestamp()

    def make_details(product_id):
        return {
            "ref": {"product": {"number": product_id}},
            "meta": {"issue_datetime_utc": "2026-01-01T00:00:00Z"},
            "warning": {
                "id": product_id,
                "info": [{"is_hazard": "false", "summary": "Recovered"}],
            },
        }

    fetcher = AsyncMock(
        side_effect=[
            warning_details_api.WarningDetailsApiError(
                429,
                f"{API_BASE}/warnings/warning/IDQ00001",
                retry_after=formatdate(base_wall + 1200, usegmt=True),
            ),
            make_details("IDQ00001"),
        ]
    )
    enrichment = WarningEnrichment(
        fetcher,
        enabled=True,
        monotonic=lambda: elapsed[0],
        wall_time=lambda: base_wall + elapsed[0],
    )
    base = map_warning_list(
        {
            "warnings": [
                {
                    "id": "IDQ00001",
                    "type": "WST",
                    "issue_datetime_utc": "2026-01-01T00:00:00Z",
                    "title": "Keep base warning",
                }
            ]
        },
        timestamp=lambda: "fixed",
    )

    first = await enrichment.enrich(base, fresh=True)
    assert first["data"][0]["title"] == "Keep base warning"
    assert first["data"][0]["enrichment_status"] == "unavailable"
    assert fetcher.await_count == 1

    elapsed[0] = 1199.0
    await enrichment.enrich(base, fresh=True)
    assert fetcher.await_count == 1

    elapsed[0] = 1200.0
    recovered = await enrichment.enrich(base, fresh=True)
    assert recovered["data"][0]["summary"] == "Recovered"
    assert recovered["data"][0]["enrichment_status"] == "complete"
    assert fetcher.await_count == 2


def test_image_cache_ignores_stale_or_non_complete_snapshots(tmp_path):
    calls = []

    async def fetch(url):
        calls.append(url)
        return b"\x89PNG\r\n\x1a\nok"

    cache = WarningImageCache(tmp_path, "local", "entry", fetch)
    asyncio.run(
        cache.apply(
            [{"enrichment_status": "unavailable", "images": [{"url": "u1"}]}],
            lambda _w: "rev",
        )
    )
    assert calls == []
