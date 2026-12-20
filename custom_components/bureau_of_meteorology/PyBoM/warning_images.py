"""Bounded content-addressed warning graphics storage."""

import asyncio
import hashlib
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote

# Image policy: tune here to keep parsing, transport and storage consistent.
MAX_IMAGES_PER_WARNING = 8
MAX_IMAGE_DOWNLOADS_PER_REFRESH = 8
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_FILES = 128
IMAGE_DOWNLOAD_TIMEOUT_SECONDS = 5


class WarningImageCache:
    """Entry-scoped cache; only fresh authoritative snapshots drive cleanup."""

    def __init__(self, root, media_id, entry_id, fetch):
        self.root = (
            Path(root)
            / "bureau_of_meteorology"
            / hashlib.sha256(entry_id.encode()).hexdigest()
        )
        self.prefix = (
            f"/media/{quote(media_id, safe='')}/bureau_of_meteorology/{self.root.name}"
        )
        self.fetch = fetch
        self.index = {}
        self.blocked = False

    def _prepare(self):
        if any(path.is_symlink() for path in (self.root, self.root.parent)):
            raise ValueError("Unsafe cache directory")
        self.root.mkdir(parents=True, exist_ok=True)

    def _valid(self, name):
        self._prepare()
        path = self.root / name
        return (
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size <= MAX_IMAGE_BYTES
            and hashlib.sha256(path.read_bytes()).hexdigest() + ".png" == name
        )

    def _store(self, body):
        if not body.startswith(b"\x89PNG\r\n\x1a\n") or len(body) > MAX_IMAGE_BYTES:
            raise ValueError("Invalid PNG signature or size")
        self._prepare()
        name = hashlib.sha256(body).hexdigest() + ".png"
        if self._valid(name):
            return name
        files = [
            p for p in self.root.iterdir() if re.fullmatch(r"[0-9a-f]{64}\.png", p.name)
        ]
        if (
            len(files) >= MAX_CACHE_FILES
            or sum(p.stat().st_size for p in files) + len(body) > MAX_CACHE_BYTES
        ):
            raise ValueError("Image cache capacity reached")
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(body)
                stream.flush()
                os.replace(temporary, self.root / name)
            finally:
                temporary.unlink(missing_ok=True)
        return name

    def _prune(self, keep):
        self._prepare()
        for path in self.root.iterdir():
            if (
                re.fullmatch(r"[0-9a-f]{64}\.png", path.name)
                and path.name not in keep
                and not path.is_symlink()
            ):
                path.unlink()

    async def apply(self, warnings, revision):
        active = set()
        attempts = 0
        for warning in warnings:
            rev = revision(warning)
            if rev is None or warning.get("enrichment_status") != "complete":
                continue
            for image in warning.get("images", []):
                key = (rev, image["url"])
                active.add(key)
                image["cache_status"] = "unavailable"
                try:
                    name = self.index.get(key)
                    if name and not await asyncio.to_thread(self._valid, name):
                        name = None
                    if (
                        not name
                        and attempts < MAX_IMAGE_DOWNLOADS_PER_REFRESH
                        and not self.blocked
                    ):
                        attempts += 1
                        body = await self.fetch(image["url"])
                        name = await asyncio.to_thread(self._store, body)
                        self.index[key] = name
                    if name:
                        image["local_url"] = f"{self.prefix}/{name}"
                        image["cache_status"] = "cached"
                except Exception as error:  # noqa: BLE001
                    if getattr(error, "status", None) in (401, 403, 429, 503):
                        self.blocked = True
        # Do not prune while any active warning lacks its details.
        if all(
            w.get("enrichment_status") in ("complete", "not_applicable")
            for w in warnings
        ):
            self.index = {
                key: name for key, name in self.index.items() if key in active
            }
            try:
                await asyncio.to_thread(self._prune, set(self.index.values()))
            except (OSError, ValueError):
                pass
