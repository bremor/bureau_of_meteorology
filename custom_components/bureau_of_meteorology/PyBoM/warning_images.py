"""Discover and cache explicit BOM warning graphics without exposing raw bytes."""

import asyncio
import logging
import re
import tempfile
from base64 import b64decode
from binascii import Error as Base64Error
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .warning_cache import Revision, WarningBulletinCache, retry_delay

_LOGGER = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES_PER_WARNING = 4
MAX_EMBEDDED_CACHE_CHARS = 32 * 1024 * 1024
MAX_CACHED_IMAGES = 32
MAX_REQUESTS_PER_REFRESH = 8
IMAGE_TIMEOUT = aiohttp.ClientTimeout(total=15)
_ALLOWED_HOSTS = frozenset({"www.bom.gov.au", "bom.gov.au", "api.weather.bom.gov.au"})
_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif"}
_EMBEDDED_TYPES = {
    "data:image/png;base64": ".png",
    "data:image/jpeg;base64": ".jpg",
    "data:image/gif;base64": ".gif",
}
_MANAGED_FILE = re.compile(r"[a-f0-9]{64}\.(?:png|jpg|jpeg|gif)")
_TEMP_FILE = re.compile(r"\.bom-[a-z0-9_]+\.tmp")


def _image_suffix(value: str) -> str | None:
    """Allow only explicit HTTPS raster image URLs on known BOM hosts."""
    if len(value) > 2048 or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 or char in '\\<>"'
        for char in value
    ):
        return None
    try:
        url = urlsplit(value)
        suffix = Path(url.path).suffix.lower()
        if (
            url.scheme == "https"
            and url.hostname in _ALLOWED_HOSTS
            and url.username is None
            and url.password is None
            and url.port in (None, 443)
            and not url.fragment
            and suffix in _TYPES
        ):
            return suffix
    except ValueError:
        pass
    return None


def _embedded_suffix(value: str) -> str | None:
    """Recognise bounded base64 raster data URIs, never active content."""
    if value[:5].lower() != "data:":
        return None
    # Check the total length before splitting or decoding large payloads.
    if len(value) > 4 * ((MAX_IMAGE_BYTES + 2) // 3) + 64:
        return None
    header, separator, encoded = value.partition(",")
    if not separator or not encoded or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        return None
    return _EMBEDDED_TYPES.get(header.lower())


def _decode_embedded(value: str) -> bytes | None:
    """Validate decoded size, encoding and raster signature."""
    suffix = _embedded_suffix(value)
    if suffix is None:
        return None
    try:
        body = b64decode(value.partition(",")[2], validate=True)
    except (Base64Error, ValueError):
        return None
    if len(body) > MAX_IMAGE_BYTES or not _valid_signature(body, suffix):
        return None
    return body


def _reference_suffix(value: str) -> str | None:
    return _embedded_suffix(value) or _image_suffix(value)


class _ImageLinks(HTMLParser):
    """Collect explicit image references, not guessed product filenames."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []
        self._ignored: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "template", "svg", "noscript"}:
            self._ignored.append(tag)
        if self._ignored or len(self.urls) >= MAX_IMAGES_PER_WARNING:
            return
        attr = "src" if tag == "img" else "href" if tag == "a" else None
        if attr is not None:
            value = dict(attrs).get(attr)
            if value and value not in self.urls and (
                _image_suffix(value) or (tag == "img" and _decode_embedded(value) is not None)
            ):
                self.urls.append(value)

    def handle_endtag(self, tag: str) -> None:
        if self._ignored and self._ignored[-1] == tag:
            self._ignored.pop()


def discover_warning_images(payload: dict[str, Any]) -> list[str]:
    """Find validated embedded raster images and explicit BOM HTTPS references."""
    data = payload.get("data")
    message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(message, str):
        return []
    parser = _ImageLinks()
    parser.feed(message)
    parser.close()
    return parser.urls


def _valid_signature(body: bytes, suffix: str) -> bool:
    """Check raster signatures and end markers, not full image decoding."""
    if suffix == ".png":
        return body.startswith(b"\x89PNG\r\n\x1a\n") and body.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82")
    if suffix in {".jpg", ".jpeg"}:
        return body.startswith(b"\xff\xd8\xff") and body.endswith(b"\xff\xd9")
    return body.startswith((b"GIF87a", b"GIF89a")) and body.endswith(b";")


@dataclass(frozen=True)
class _ImageResult:
    """Download outcome, including server retry restrictions."""

    body: bytes | None = None
    status: int | None = None
    retry_after: str | None = None


async def _download(session: aiohttp.ClientSession, url: str) -> _ImageResult:
    suffix = _image_suffix(url)
    if suffix is None:
        return _ImageResult()
    try:
        async with session.get(url, timeout=IMAGE_TIMEOUT, allow_redirects=False) as response:
            status = response.status
            retry_after = response.headers.get("Retry-After")
            if status != 200:
                return _ImageResult(status=status, retry_after=retry_after)
            if response.content_type != _TYPES[suffix] or (
                response.content_length is not None and response.content_length > MAX_IMAGE_BYTES
            ):
                return _ImageResult(status=status)
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                if len(body) + len(chunk) > MAX_IMAGE_BYTES:
                    return _ImageResult(status=status)
                body.extend(chunk)
            content = bytes(body)
            if _valid_signature(content, suffix):
                return _ImageResult(body=content, status=status)
            return _ImageResult(status=status)
    except (aiohttp.ClientError, TimeoutError):
        return _ImageResult()


class WarningImageCache:
    """Per-collector disk cache scoped to a configured local media directory.

    The enrichment lock serialises calls. No raw images enter warning attributes.
    All filesystem work runs through an executor (HA's when used in HA).
    """

    def __init__(
        self,
        media_root: Path,
        entry_id: str,
        *,
        executor: Callable[..., Any] = asyncio.to_thread,
    ) -> None:
        namespace = sha256(entry_id.encode()).hexdigest()
        self._root = Path(media_root)
        self._parent = self._root / "bureau_of_meteorology"
        self._directory = self._parent / namespace
        self._prefix = f"/media/local/bureau_of_meteorology/{namespace}"
        self._executor = executor
        self._candidates: dict[Revision, list[str]] = {}
        self._ready: dict[tuple[Revision, str], str] = {}
        self._retry_at: dict[tuple[Revision, str], float] = {}
        self._denied = False
        self._blocked_until = 0.0

    async def async_discover(self, payload: dict[str, Any]) -> list[str]:
        """Parse and validate image candidates outside the event loop."""
        return await self._executor(discover_warning_images, payload)

    def remember(self, revision: Revision, urls: list[str]) -> None:
        """Remember references only for a validated, matching bulletin revision."""
        # Bound the retained encoded data across active revisions. The source
        # is kept to allow local recovery if a cached image file is removed.
        budget = MAX_EMBEDDED_CACHE_CHARS - sum(
            len(url)
            for key, sources in self._candidates.items()
            if key != revision
            for url in sources
            if url[:5].lower() == "data:"
        )
        candidates: list[str] = []
        for url in dict.fromkeys(urls):
            if len(candidates) >= MAX_IMAGES_PER_WARNING:
                break
            if _embedded_suffix(url):
                if len(url) > budget:
                    continue
                budget -= len(url)
            elif not _image_suffix(url):
                continue
            candidates.append(url)
        self._candidates[revision] = candidates

    def prune(self, active: set[Revision]) -> None:
        """Release obsolete candidate data before accepting new revisions."""
        for revision in self._candidates.keys() - active:
            del self._candidates[revision]

    def _filename(self, revision: Revision, url: str) -> str:
        key = sha256(repr((revision, url)).encode()).hexdigest()
        return key + str(_reference_suffix(url))

    def _check_directory(self) -> None:
        if self._parent.is_symlink() or self._directory.is_symlink():
            raise OSError("Unsafe warning image cache directory")

    def _reconcile(self, keep: set[str]) -> set[str]:
        """Delete only integration-managed files in this entry's directory."""
        self._check_directory()
        if not self._directory.exists():
            return set()
        existing = set()
        for path in self._directory.iterdir():
            if not (_MANAGED_FILE.fullmatch(path.name) or _TEMP_FILE.fullmatch(path.name)):
                continue
            if path.is_symlink() or path.is_file():
                if path.name in keep and not path.is_symlink():
                    existing.add(path.name)
                else:
                    path.unlink()
        return existing

    def _write(self, name: str, body: bytes) -> None:
        self._check_directory()
        self._directory.mkdir(parents=True, exist_ok=True)
        self._check_directory()
        with tempfile.NamedTemporaryFile(
            dir=self._directory, prefix=".bom-", suffix=".tmp", delete=False
        ) as temporary:
            path = Path(temporary.name)
            try:
                temporary.write(body)
                temporary.close()
                path.replace(self._directory / name)
            finally:
                path.unlink(missing_ok=True)

    async def async_refresh(
        self,
        session: aiohttp.ClientSession,
        active: set[Revision],
        bulletin_cache: WarningBulletinCache,
    ) -> None:
        """Prune obsolete files and fetch bounded missing images once per revision."""
        self.prune(active)
        targets = [
            (revision, url)
            for revision, urls in self._candidates.items()
            for url in urls
        ][:MAX_CACHED_IMAGES]
        target_keys = set(targets)
        for mapping in (self._ready, self._retry_at):
            for key in mapping.keys() - target_keys:
                del mapping[key]
        try:
            existing = await self._executor(self._reconcile, set(self._ready.values()))
        except OSError:
            _LOGGER.exception("Unable to reconcile warning image cache")
            self._ready.clear()
            return
        for key, name in list(self._ready.items()):
            if name not in existing:
                del self._ready[key]
        attempts = 0
        for revision, url in targets:
            key = revision, url
            now = bulletin_cache.monotonic()
            if key in self._ready or now < self._retry_at.get(key, 0.0):
                continue
            if _embedded_suffix(url):
                # Already received in a validated bulletin; no network request.
                result = _ImageResult(body=await self._executor(_decode_embedded, url))
            else:
                if (
                    self._denied or bulletin_cache.access_denied
                    or now < self._blocked_until or now < bulletin_cache.blocked_until
                    or attempts >= MAX_REQUESTS_PER_REFRESH
                ):
                    continue
                attempts += 1
                result = await _download(session, url)
            if result.body is not None:
                name = self._filename(revision, url)
                try:
                    await self._executor(self._write, name, result.body)
                except OSError:
                    _LOGGER.exception("Unable to store warning image")
                else:
                    self._ready[key] = name
                    self._retry_at.pop(key, None)
                    continue
            delay = retry_delay(result.retry_after, bulletin_cache.wall_time())
            deadline = bulletin_cache.monotonic() + delay
            self._retry_at[key] = deadline
            if result.status == 403:
                self._denied = True
                _LOGGER.warning("Warning image access denied; suspended for this collector")
            elif result.status == 429 or (result.status == 503 and result.retry_after is not None):
                self._blocked_until = max(self._blocked_until, deadline)

    def urls(self, revision: Revision) -> list[str]:
        """Return only successfully stored local media URLs for this revision."""
        return [
            f"{self._prefix}/{name}"
            for url in self._candidates.get(revision, [])
            if (name := self._ready.get((revision, url))) is not None
        ]

    async def async_clear(self) -> None:
        """Clean this entry's managed images on unload."""
        self._candidates.clear()
        self._ready.clear()
        self._retry_at.clear()
        try:
            await self._executor(self._reconcile, set())
        except OSError:
            _LOGGER.exception("Unable to clear warning image cache")
