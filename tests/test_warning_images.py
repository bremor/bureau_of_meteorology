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
