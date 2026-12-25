"""Bounded content-addressed warning graphics storage."""

import asyncio
import hashlib
import math
import os
import re
import shutil
import tempfile
import time
from datetime import UTC
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

# Image policy: tune here to keep parsing, transport and storage consistent.
MAX_IMAGES_PER_WARNING = 8
MAX_IMAGE_DOWNLOADS_PER_REFRESH = 8
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_FILES = 128
IMAGE_DOWNLOAD_TIMEOUT_SECONDS = 5
IMAGE_RETRY_COOLDOWN_SECONDS = 900


def _retry_delay(value: str | None, now: float) -> float:
    """Respect an HTTP Retry-After value without shortening the cooldown."""
    if isinstance(value, str):
        value = value.strip()
        if value.isascii() and value.isdecimal():
            try:
                seconds = float(value)
                if math.isfinite(seconds):
                    return max(IMAGE_RETRY_COOLDOWN_SECONDS, seconds)
            except (ValueError, OverflowError):
                pass
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(IMAGE_RETRY_COOLDOWN_SECONDS, date.timestamp() - now)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return IMAGE_RETRY_COOLDOWN_SECONDS


class WarningImageCache:
    """Entry-scoped cache; only fresh authoritative snapshots drive cleanup."""

    @staticmethod
    def entry_directory(root, entry_id):
        """Resolve only the integration-owned directory for a config entry."""
        return (
            Path(root)
            / "bureau_of_meteorology"
            / hashlib.sha256(entry_id.encode()).hexdigest()
        )

    @classmethod
    def remove_entry_files(cls, root, entry_id):
        """Remove only this entry's images when caching is turned off or removed."""
        directory = cls.entry_directory(root, entry_id)
        if directory.is_symlink() or directory.parent.is_symlink():
            raise ValueError("Unsafe cache directory")
        if directory.is_dir():
            shutil.rmtree(directory)

    def __init__(
        self,
        root,
        media_id,
        entry_id,
        fetch,
        *,
        monotonic=time.monotonic,
        wall_time=time.time,
    ):
        self.root = self.entry_directory(root, entry_id)
        self.prefix = (
            f"/media/{quote(media_id, safe='')}/bureau_of_meteorology/{self.root.name}"
        )
        self.fetch = fetch
        self.index = {}
        self.blocked = False  # Only authorization failures are sticky.
        self._blocked_until = 0.0
        self._failed_until = {}
        self._monotonic = monotonic
        self._wall_time = wall_time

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
                        and self._monotonic() >= self._blocked_until
                        and self._monotonic() >= self._failed_until.get(key, 0.0)
                    ):
                        attempts += 1
                        body = await self.fetch(image["url"])
                        name = await asyncio.to_thread(self._store, body)
                        self.index[key] = name
                        self._failed_until.pop(key, None)
                    if name:
                        image["local_url"] = f"{self.prefix}/{name}"
                        image["cache_status"] = "cached"
                except Exception as error:  # noqa: BLE001
                    status = getattr(error, "status", None)
                    if status in (401, 403):
                        self.blocked = True
                    elif status in (429, 503):
                        retry_after = getattr(error, "retry_after", None)
                        deadline = self._monotonic() + _retry_delay(
                            retry_after, self._wall_time()
                        )
                        self._blocked_until = max(self._blocked_until, deadline)
                    else:
                        self._failed_until[key] = (
                            self._monotonic() + IMAGE_RETRY_COOLDOWN_SECONDS
                        )
        now = self._monotonic()
        self._failed_until = {
            key: deadline
            for key, deadline in self._failed_until.items()
            if deadline > now
        }
        # Do not prune while any active warning lacks its details.
        if all(
            w.get("enrichment_status") in ("complete", "not_applicable")
            for w in warnings
        ):
            self.index = {
                key: name for key, name in self.index.items() if key in active
            }
            self._failed_until = {
                key: deadline
                for key, deadline in self._failed_until.items()
                if key in active
            }
            try:
                await asyncio.to_thread(self._prune, set(self.index.values()))
            except (OSError, ValueError):
                pass
