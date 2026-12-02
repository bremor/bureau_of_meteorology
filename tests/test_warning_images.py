"""Exercise real warning image acquisition, storage and enrichment offline."""

import asyncio
import sys
from base64 import b64decode, b64encode
from copy import deepcopy
from pathlib import Path
from struct import pack
from unittest.mock import patch
from zlib import compress, crc32

import aiohttp
import pytest

PYBOM_ROOT = Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
if str(PYBOM_ROOT) not in sys.path:
    sys.path.insert(0, str(PYBOM_ROOT))

from PyBoM import warning_images
from PyBoM.warning_bulletin import URL_WARNING_BULLETIN
from PyBoM.warning_cache import WarningBulletinCache
from PyBoM.warning_enrichment import async_enrich_warnings

IMAGE = "https://www.bom.gov.au/example/synthetic-warning.png"
SECOND = "https://www.bom.gov.au/example/second-warning.png"
WARNING = {"id": "TEST_IMAGE_001", "type": "severe_thunderstorm_warning", "issue_time": "2026-01-01T00:00:00Z"}
REVISION = (WARNING["id"], WARNING["issue_time"])
BULLETIN = URL_WARNING_BULLETIN + WARNING["id"]
# Synthetic 1x1 PNG, not a BOM image or captured bulletin.
PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPgEpEDAABoAD1UCKP3AAAAAElFTkSuQmCC")


class Clock:
    def __init__(self):
        self.elapsed = 0.0

    def monotonic(self):
        return self.elapsed

    def wall_time(self):
        return 1767225600.0 + self.elapsed

    def cache(self):
        return WarningBulletinCache(monotonic=self.monotonic, wall_time=self.wall_time)


class Response:
    def __init__(self, *, payload=None, body=PNG, status=200, content_type="image/png", headers=None, content_length=None):
        self.payload = payload
        self.body = body
        self.status = status
        self.content_type = content_type
        self.headers = headers or {}
        self.content_length = content_length
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return deepcopy(self.payload)

    async def iter_chunked(self, size):
        for index in range(0, len(self.body), size):
            yield self.body[index:index + size]


class Session:
    def __init__(self, *responses):
        self.pending = list(responses)
        self.requests = []

    def get(self, url, **kwargs):
        self.requests.append(url)
        assert kwargs == {"timeout": aiohttp.ClientTimeout(total=15), "allow_redirects": False}
        expected, response = self.pending.pop(0)
        assert url == expected
        return response


def payload(warning, message):
    return {"metadata": {}, "data": {**warning, "message": message}}


def warning_list(*warnings):
    return {"metadata": {}, "data": list(warnings)}


def message(*urls):
    return "<p>Summary: Synthetic warning.</p>" + "".join(f'<img src="{url}">' for url in urls)


def files(root):
    return sorted(root.rglob("*.png"))


@pytest.mark.parametrize(
    "url",
    [
        "http://www.bom.gov.au/a.png", "https://evil.example/a.png",
        "https://www.bom.gov.au.evil.example/a.png", "https://www.bom.gov.au@evil.example/a.png",
        "https://user@www.bom.gov.au/a.png", "https://www.bom.gov.au:8443/a.png",
        "https://127.0.0.1/a.png", "//www.bom.gov.au/a.png", "/a.png",
        "data:image/png;base64,AAAA", "file:///tmp/a.png", "https://www.bom.gov.au/a.svg",
        "https://www.bom.gov.au/a.png#fragment", "https://www.bom.gov.au/a.png\n",
    ],
)
def test_discovery_rejects_unsafe_urls(url):
    assert warning_images.discover_warning_images(payload(WARNING, message(url))) == []


def test_discovery_deduplicates_and_limits_images():
    html = (
        f'<img src="{IMAGE}"><a href="{IMAGE}">Duplicate</a>'
        f'<a href="{SECOND}">Graphic</a><script><img src="https://www.bom.gov.au/ignored.png"></script>'
        '<img src="https://www.bom.gov.au/third.jpg"><img src="https://www.bom.gov.au/fourth.gif">'
        '<img src="https://www.bom.gov.au/fifth.png">'
    )
    assert warning_images.discover_warning_images(payload(WARNING, html)) == [
        IMAGE, SECOND, "https://www.bom.gov.au/third.jpg", "https://www.bom.gov.au/fourth.gif"
    ]


@pytest.mark.asyncio
async def test_image_lifecycle_through_enrichment(tmp_path):
    clock = Clock()
    cache = clock.cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    source = warning_list(WARNING)
    first = Session((BULLETIN, Response(payload=payload(WARNING, message(IMAGE)))), (IMAGE, Response()))
    output = await async_enrich_warnings(first, source, cache, images)
    row = output["data"][0]
    assert row["enrichment_status"] == "complete"
    assert row["summary"] == "Synthetic warning."
    assert row["image_urls"] == [row["image_url"]]
    assert row["image_url"].startswith("/media/local/bureau_of_meteorology/")
    stored = files(tmp_path)
    assert len(stored) == 1 and stored[0].read_bytes() == PNG
    assert row["image_url"] == "/media/local/" + stored[0].relative_to(tmp_path).as_posix()
    assert "image_url" not in source["data"][0]
    assert first.requests == [BULLETIN, IMAGE]
    assert not first.pending
    unchanged = Session()
    assert await async_enrich_warnings(unchanged, source, cache, images) == output
    assert not unchanged.requests
    revised = {**WARNING, "issue_time": "2026-01-01T01:00:00Z"}
    updated = Session((BULLETIN, Response(payload=payload(revised, message(SECOND)))), (SECOND, Response()))
    output2 = await async_enrich_warnings(updated, warning_list(revised), cache, images)
    assert output2["data"][0]["image_url"] != row["image_url"]
    assert len(files(tmp_path)) == 1 and not stored[0].exists()
    assert updated.requests == [BULLETIN, SECOND]
    no_warning = Session()
    assert await async_enrich_warnings(no_warning, warning_list(), cache, images) == warning_list()
    assert not files(tmp_path) and not no_warning.requests


@pytest.mark.asyncio
async def test_image_only_bulletin_does_not_refetch_bulletin(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    source = warning_list(WARNING)
    first = Session((BULLETIN, Response(payload=payload(WARNING, f'<img src="{IMAGE}">'))), (IMAGE, Response()))
    output = await async_enrich_warnings(first, source, cache, images)
    assert output["data"][0]["enrichment_status"] == "complete"
    assert output["data"][0]["image_url"]
    second = Session()
    assert await async_enrich_warnings(second, source, cache, images) == output
    assert not second.requests


@pytest.mark.asyncio
async def test_images_not_enabled_by_default(tmp_path):
    cache = Clock().cache()
    session = Session((BULLETIN, Response(payload=payload(WARNING, message(IMAGE)))))
    row = (await async_enrich_warnings(session, warning_list(WARNING), cache))["data"][0]
    assert "image_url" not in row and "image_urls" not in row
    assert session.requests == [BULLETIN]
    assert not files(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        Response(status=302, headers={"Location": "https://www.bom.gov.au/other.png"}),
        Response(content_type="text/html"),
        Response(content_type="image/jpeg"),
        Response(body=b"<html>Access denied</html>"),
        Response(body=PNG[:-12]),
        Response(content_length=warning_images.MAX_IMAGE_BYTES + 1),
    ],
)
async def test_invalid_downloads_preserve_warning_and_cooldown(tmp_path, response):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    session = Session((BULLETIN, Response(payload=payload(WARNING, message(IMAGE)))), (IMAGE, response))
    output = await async_enrich_warnings(session, warning_list(WARNING), cache, images)
    assert output["data"][0]["summary"] == "Synthetic warning."
    assert "image_url" not in output["data"][0]
    assert not files(tmp_path)
    unchanged = Session()
    assert await async_enrich_warnings(unchanged, warning_list(WARNING), cache, images) == output
    assert not unchanged.requests


@pytest.mark.asyncio
async def test_streaming_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(warning_images, "MAX_IMAGE_BYTES", len(PNG) - 1)
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])
    await images.async_refresh(Session((IMAGE, Response())), {REVISION}, cache)
    assert not images.urls(REVISION) and not files(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 503])
async def test_image_access_restrictions(tmp_path, status):
    clock = Clock()
    cache = clock.cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE, SECOND])
    session = Session((IMAGE, Response(status=status, headers={"Retry-After": "1800"})))
    await images.async_refresh(session, {REVISION}, cache)
    assert session.requests == [IMAGE]
    clock.elapsed = 1799
    await images.async_refresh(Session(), {REVISION}, cache)
    clock.elapsed = 1800
    if status == 403:
        await images.async_refresh(Session(), {REVISION}, cache)
        assert not images.urls(REVISION)
    else:
        resumed = Session((IMAGE, Response()), (SECOND, Response()))
        await images.async_refresh(resumed, {REVISION}, cache)
        assert resumed.requests == [IMAGE, SECOND]
        assert len(images.urls(REVISION)) == 2


@pytest.mark.asyncio
async def test_bulletin_access_denial_also_blocks_images(tmp_path):
    cache = Clock().cache()
    cache.access_denied = True
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])
    await images.async_refresh(Session(), {REVISION}, cache)
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_expired_warning_prunes_images(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])
    await images.async_refresh(Session((IMAGE, Response())), {REVISION}, cache)
    expired = {**WARNING, "expiry_time": "2026-01-01T00:00:00Z"}
    output = await async_enrich_warnings(Session(), warning_list(expired), cache, images)
    assert output["data"][0]["enrichment_status"] == "not_applicable"
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_entry_isolation_and_unload(tmp_path):
    cache = Clock().cache()
    first = warning_images.WarningImageCache(tmp_path, "first")
    second = warning_images.WarningImageCache(tmp_path, "second")
    for images in (first, second):
        images.remember(REVISION, [IMAGE])
        await images.async_refresh(Session((IMAGE, Response())), {REVISION}, cache)
    assert len(files(tmp_path)) == 2
    assert first.urls(REVISION) != second.urls(REVISION)
    unrelated = files(tmp_path)[0].parent / "unrelated.png"
    unrelated.write_bytes(b"not owned by integration")
    await first.async_clear()
    await second.async_clear()
    assert files(tmp_path) == [unrelated]


@pytest.mark.asyncio
async def test_refresh_removes_previous_revision_after_restart(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])
    await images.async_refresh(Session((IMAGE, Response())), {REVISION}, cache)
    restarted = warning_images.WarningImageCache(tmp_path, "entry")
    await restarted.async_refresh(Session(), set(), Clock().cache())
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_local_storage_failure_does_not_remove_warning(tmp_path):
    cache = Clock().cache()
    # A symlink at the owned directory boundary must never be followed.
    target = tmp_path / "other"
    target.mkdir()
    (tmp_path / "bureau_of_meteorology").symlink_to(target, target_is_directory=True)
    images = warning_images.WarningImageCache(tmp_path, "entry")
    session = Session((BULLETIN, Response(payload=payload(WARNING, message(IMAGE)))))
    output = await async_enrich_warnings(session, warning_list(WARNING), cache, images)
    assert output["data"][0]["summary"] == "Synthetic warning."
    assert "image_url" not in output["data"][0]
    assert not list(target.iterdir())


@pytest.mark.asyncio
async def test_cancellation_propagates(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])

    class CancelledSession:
        def get(self, *_args, **_kwargs):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await images.async_refresh(CancelledSession(), {REVISION}, cache)
    assert not files(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize("embedded_source", [False, True])
async def test_actual_collector_image_lifecycle(tmp_path, embedded_source):
    """Run the actual collector through the existing offline HTTP harness."""
    pytest.importorskip("homeassistant")
    from warning_replay import (
        EMPTY,
        FLOOD,
        SINGLE,
        Frame,
        ReplayClock,
        ReplaySession,
        detail,
    )

    from custom_components.bureau_of_meteorology.PyBoM import (
        collector as collector_module,
    )
    from custom_components.bureau_of_meteorology.PyBoM.warning_images import (
        WarningImageCache,
    )

    collector = collector_module.Collector(-12.463763, 130.844398)
    collector._warning_enrichment_enabled = True
    collector._warning_bulletin_cache = ReplayClock().cache()
    collector.warning_image_cache = WarningImageCache(tmp_path, "collector")
    image_source = embedded() if embedded_source else IMAGE
    first = ReplaySession(Frame(SINGLE, SINGLE, bulletins=(detail(FLOOD, message(image_source)),)), first=True)
    original_get = first.get

    def get(url, **kwargs):
        if url == IMAGE:
            first.requests.append(url)
            assert kwargs == {"timeout": aiohttp.ClientTimeout(total=15), "allow_redirects": False}
            return Response()
        return original_get(url, **kwargs)

    first.get = get
    with patch.object(collector_module.aiohttp, "ClientSession", first.open):
        await collector.async_update(no_throttle=True)
    assert collector.last_update_success and not first.pending and not first.errors
    if embedded_source:
        assert len(first.requests) == 6 and IMAGE not in first.requests
    else:
        assert len(first.requests) == 7 and first.requests[-1] == IMAGE
    original = deepcopy(collector.warnings_data)
    assert original["data"][0]["image_url"]
    assert len(files(tmp_path)) == 1
    assert collector._cache["warnings"]["data"] == SINGLE
    second = ReplaySession(Frame(SINGLE, SINGLE), first=False)
    with patch.object(collector_module.aiohttp, "ClientSession", second.open):
        await collector.async_update(no_throttle=True)
    assert collector.last_update_success and not second.pending and not second.errors
    assert len(second.requests) == 4 and collector.warnings_data == original
    third = ReplaySession(Frame(EMPTY, EMPTY), first=False)
    with patch.object(collector_module.aiohttp, "ClientSession", third.open):
        await collector.async_update(no_throttle=True)
    assert collector.last_update_success and collector.warnings_data == EMPTY
    assert len(third.requests) == 4 and not files(tmp_path)


@pytest.mark.asyncio
async def test_no_image_references_never_requests_images(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    session = Session((BULLETIN, Response(payload=payload(WARNING, message()))))
    output = await async_enrich_warnings(session, warning_list(WARNING), cache, images)
    assert session.requests == [BULLETIN]
    assert "image_url" not in output["data"][0]
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_stale_bulletin_image_references_never_downloaded(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    stale = {**WARNING, "issue_time": "2025-12-31T00:00:00Z"}
    session = Session((BULLETIN, Response(payload=payload(stale, message(IMAGE)))))
    output = await async_enrich_warnings(session, warning_list(WARNING), cache, images)
    assert session.requests == [BULLETIN]
    assert output["data"][0]["enrichment_status"] == "unavailable"
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_image_limits_and_deferred_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(warning_images, "MAX_REQUESTS_PER_REFRESH", 1)
    monkeypatch.setattr(warning_images, "MAX_CACHED_IMAGES", 2)
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    other_revision = ("TEST_OTHER", REVISION[1])
    images.remember(REVISION, [IMAGE, SECOND])
    images.remember(other_revision, ["https://www.bom.gov.au/example/other.png"])
    active = {REVISION, other_revision}
    await images.async_refresh(Session((IMAGE, Response())), active, cache)
    assert len(images.urls(REVISION)) == 1
    await images.async_refresh(Session((SECOND, Response())), active, cache)
    assert len(images.urls(REVISION)) == 2
    await images.async_refresh(Session(), active, cache)
    assert not images.urls(other_revision)
    assert len(files(tmp_path)) == 2


@pytest.mark.asyncio
async def test_missing_cached_file_is_retrieved_again(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE])
    await images.async_refresh(Session((IMAGE, Response())), {REVISION}, cache)
    files(tmp_path)[0].unlink()
    session = Session((IMAGE, Response()))
    await images.async_refresh(session, {REVISION}, cache)
    assert session.requests == [IMAGE] and len(files(tmp_path)) == 1



def embedded(body=PNG, mime="image/png"):
    return f"data:{mime};base64,{b64encode(body).decode('ascii')}"


@pytest.mark.parametrize(
    "uri",
    [
        "data:image/svg+xml;base64,PHN2Zz4=",
        "data:text/html;base64,PGh0bWw+",
        "data:image/png;base64,!!!!",
        "data:image/png,not-base64",
        "data:image/png;base64,AAAA",
        embedded(PNG[:-12]),
        embedded(PNG, "image/jpeg"),
    ],
)
def test_invalid_embedded_images_rejected(uri):
    assert warning_images.discover_warning_images(payload(WARNING, message(uri))) == []


def test_embedded_size_limit(monkeypatch):
    monkeypatch.setattr(warning_images, "MAX_IMAGE_BYTES", len(PNG) - 1)
    assert warning_images.discover_warning_images(payload(WARNING, message(embedded()))) == []


@pytest.mark.asyncio
async def test_four_embedded_images_lifecycle(tmp_path):
    # Four distinct synthetic PNGs generated using the standard library.
    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    bodies = [
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", compress(bytes((0, colour, 0, 0))))
        + chunk(b"IEND", b"")
        for colour in range(4)
    ]
    sources = [embedded(body) for body in bodies]
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    source = warning_list(WARNING)
    first = Session((BULLETIN, Response(payload=payload(WARNING, message(*sources)))))
    output = await async_enrich_warnings(first, source, cache, images)
    row = output["data"][0]
    assert row["enrichment_status"] == "complete"
    assert len(row["image_urls"]) == 4
    assert row["image_url"] == row["image_urls"][0]
    assert {path.read_bytes() for path in files(tmp_path)} == set(bodies)
    assert "base64" not in repr(output)
    assert first.requests == [BULLETIN]
    unchanged = Session()
    assert await async_enrich_warnings(unchanged, source, cache, images) == output
    assert not unchanged.requests
    files(tmp_path)[0].unlink()
    assert await async_enrich_warnings(unchanged, source, cache, images) == output
    assert len(files(tmp_path)) == 4 and not unchanged.requests
    old_paths = files(tmp_path)
    revised = {**WARNING, "issue_time": "2026-01-01T01:00:00Z"}
    updated = Session((BULLETIN, Response(payload=payload(revised, message(sources[0])))))
    newer = await async_enrich_warnings(updated, warning_list(revised), cache, images)
    assert newer["data"][0]["image_url"] != row["image_url"]
    assert len(files(tmp_path)) == 1 and not any(path.exists() for path in old_paths)
    assert updated.requests == [BULLETIN]
    await async_enrich_warnings(Session(), warning_list(), cache, images)
    assert not files(tmp_path)


@pytest.mark.asyncio
async def test_embedded_storage_not_blocked_by_remote_rate_limit(tmp_path):
    cache = Clock().cache()
    images = warning_images.WarningImageCache(tmp_path, "entry")
    images.remember(REVISION, [IMAGE, embedded()])
    session = Session((IMAGE, Response(status=429, headers={"Retry-After": "1800"})))
    await images.async_refresh(session, {REVISION}, cache)
    assert session.requests == [IMAGE]
    assert len(images.urls(REVISION)) == 1
    assert files(tmp_path)[0].read_bytes() == PNG


def test_embedded_memory_budget_and_prune(tmp_path, monkeypatch):
    uri = embedded()
    monkeypatch.setattr(warning_images, "MAX_EMBEDDED_CACHE_CHARS", len(uri))
    images = warning_images.WarningImageCache(tmp_path, "entry")
    other = ("TEST_OTHER", REVISION[1])
    images.remember(REVISION, [uri])
    images.remember(other, [uri])
    assert images._candidates[other] == []
    images.prune({other})
    images.remember(other, [uri])
    assert images._candidates[other] == [uri]
