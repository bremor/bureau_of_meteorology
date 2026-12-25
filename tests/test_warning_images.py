"""Offline content-addressed storage tests."""

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1] / "custom_components/bureau_of_meteorology"
    ),
)
from PyBoM.warning_images import WarningImageCache


def test_content_addressing(tmp_path):
    cache = WarningImageCache(tmp_path, "local", "entry", None)
    body = b"\x89PNG\r\n\x1a\nexample"
    name = cache._store(body)
    assert name == hashlib.sha256(body).hexdigest() + ".png"
    assert cache._store(body) == name
    assert cache._store(body + b"changed") != name
    assert len(list(cache.root.iterdir())) == 2
    cache._prune({name})
    assert list(cache.root.iterdir()) == [cache.root / name]
    (cache.root / name).write_bytes(b"corrupt")
    assert not cache._valid(name)


def test_reject_non_png(tmp_path):
    cache = WarningImageCache(tmp_path, "local", "entry", None)
    with pytest.raises(ValueError):
        cache._store(b"not an image")


def test_download_budget(tmp_path):
    import asyncio

    from PyBoM.warning_images import MAX_IMAGE_DOWNLOADS_PER_REFRESH

    calls = []

    async def fetch(url):
        calls.append(url)
        return b"\x89PNG\r\n\x1a\n" + url.encode()

    cache = WarningImageCache(tmp_path, "local", "entry", fetch)
    warnings = [
        {"enrichment_status": "complete", "images": [{"url": str(i)}]}
        for i in range(MAX_IMAGE_DOWNLOADS_PER_REFRESH + 1)
    ]
    asyncio.run(cache.apply(warnings, lambda warning: "revision"))
    assert len(calls) == MAX_IMAGE_DOWNLOADS_PER_REFRESH
    assert warnings[-1]["images"][0]["cache_status"] == "unavailable"
    asyncio.run(cache.apply(warnings, lambda warning: "revision"))
    assert len(calls) == MAX_IMAGE_DOWNLOADS_PER_REFRESH + 1
    assert warnings[-1]["images"][0]["cache_status"] == "cached"


@pytest.mark.parametrize("status", [429, 503])
def test_temporary_http_error_retries_after_cooldown(tmp_path, status):
    """Temporary BoM failures must not permanently disable image downloads."""
    import asyncio

    from PyBoM.warning_images import IMAGE_RETRY_COOLDOWN_SECONDS

    class HttpFailure(Exception):
        def __init__(self, status, retry_after=None):
            self.status = status
            self.retry_after = retry_after

    now = [100.0]
    calls = []

    async def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            raise HttpFailure(status, str(IMAGE_RETRY_COOLDOWN_SECONDS + 60))
        return b"\x89PNG\r\n\x1a\ncontent"

    cache = WarningImageCache(
        tmp_path,
        "local",
        "entry",
        fetch,
        monotonic=lambda: now[0],
        wall_time=lambda: 1_767_000_000.0,
    )

    def warnings():
        return [{"enrichment_status": "complete", "images": [{"url": "url"}]}]

    first = warnings()
    asyncio.run(cache.apply(first, lambda _warning: "revision"))
    assert len(calls) == 1
    assert not cache.blocked
    assert first[0]["images"][0]["cache_status"] == "unavailable"

    now[0] += IMAGE_RETRY_COOLDOWN_SECONDS + 59
    asyncio.run(cache.apply(warnings(), lambda _warning: "revision"))
    assert len(calls) == 1

    now[0] += 1
    result = warnings()
    asyncio.run(cache.apply(result, lambda _warning: "revision"))
    assert len(calls) == 2
    assert result[0]["images"][0]["cache_status"] == "cached"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failure_blocks_until_new_cache_instance(tmp_path, status):
    import asyncio

    class HttpFailure(Exception):
        def __init__(self):
            self.status = status

    calls = []

    async def fetch(url):
        calls.append(url)
        raise HttpFailure()

    cache = WarningImageCache(tmp_path, "local", "entry", fetch)
    for _ in range(2):
        asyncio.run(
            cache.apply(
                [{"enrichment_status": "complete", "images": [{"url": "url"}]}],
                lambda _warning: "revision",
            )
        )
    assert cache.blocked
    assert len(calls) == 1


def test_http_retry_after_date_and_malformed_value():
    from email.utils import formatdate

    from PyBoM.warning_images import IMAGE_RETRY_COOLDOWN_SECONDS, _retry_delay

    now = 1_767_000_000.0
    assert _retry_delay(formatdate(now + 3600, usegmt=True), now) == 3600
    assert _retry_delay("not a date", now) == IMAGE_RETRY_COOLDOWN_SECONDS
    assert _retry_delay("1", now) == IMAGE_RETRY_COOLDOWN_SECONDS
    assert _retry_delay("9" * 500, now) == IMAGE_RETRY_COOLDOWN_SECONDS


def test_remove_entry_files_only_removes_owned_cache(tmp_path):
    cache = WarningImageCache(tmp_path, "local", "entry", None)
    other = WarningImageCache(tmp_path, "local", "another-entry", None)
    cache._store(b"\x89PNG\r\n\x1a\nfirst")
    other._store(b"\x89PNG\r\n\x1a\nsecond")
    untouched = tmp_path / "unrelated.txt"
    untouched.write_text("keep me")

    WarningImageCache.remove_entry_files(tmp_path, "entry")
    assert not cache.root.exists()
    assert other.root.exists()
    assert untouched.read_text() == "keep me"
    WarningImageCache.remove_entry_files(tmp_path, "entry")  # idempotent


def test_remove_entry_files_refuses_symlink(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    other_file = other / "keep.txt"
    other_file.write_text("keep me")
    directory = WarningImageCache.entry_directory(tmp_path, "entry")
    directory.parent.mkdir()
    directory.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="Unsafe cache directory"):
        WarningImageCache.remove_entry_files(tmp_path, "entry")
    assert other_file.read_text() == "keep me"


def test_non_rate_limit_image_error_respects_per_image_cooldown(tmp_path):
    import asyncio

    from PyBoM.warning_images import IMAGE_RETRY_COOLDOWN_SECONDS

    class NotFoundError(Exception):
        status = 404

    now = [100.0]
    calls = []
    fail_first = [True]

    async def fetch(url):
        calls.append(url)
        if url == "url-1" and fail_first[0]:
            raise NotFoundError()
        return b"\x89PNG\r\n\x1a\n" + url.encode()

    cache = WarningImageCache(
        tmp_path,
        "local",
        "entry",
        fetch,
        monotonic=lambda: now[0],
        wall_time=lambda: 1_767_000_000.0,
    )

    def warnings():
        return [
            {
                "enrichment_status": "complete",
                "images": [{"url": "url-1"}, {"url": "url-2"}],
            }
        ]

    first = warnings()
    asyncio.run(cache.apply(first, lambda _warning: "revision"))
    assert calls == ["url-1", "url-2"]
    assert first[0]["images"][0]["cache_status"] == "unavailable"
    assert first[0]["images"][1]["cache_status"] == "cached"

    # Before cooldown expires, url-1 is not retried.
    now[0] += IMAGE_RETRY_COOLDOWN_SECONDS - 1
    asyncio.run(cache.apply(warnings(), lambda _warning: "revision"))
    assert calls == ["url-1", "url-2"]

    # After cooldown expires, url-1 is retried and succeeds.
    fail_first[0] = False
    now[0] += 1
    third = warnings()
    asyncio.run(cache.apply(third, lambda _warning: "revision"))
    assert calls == ["url-1", "url-2", "url-1"]
    assert third[0]["images"][0]["cache_status"] == "cached"
