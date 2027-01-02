"""Shared validation, retry timing, and bounded reads for BoM warnings."""

from __future__ import annotations

import math
import re
from datetime import UTC
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import aiohttp

WARNING_PRODUCT_ID_PATTERN = r"ID[A-Z][0-9]{5}"
_WARNING_PRODUCT_ID_RE = re.compile(WARNING_PRODUCT_ID_PATTERN)
_WARNING_PRODUCT_PATH_RE = re.compile(rf"/products/{WARNING_PRODUCT_ID_PATTERN}")


def is_valid_warning_product_id(value: object) -> bool:
    """Return True only for a bare BoM warning product ID."""
    return (
        isinstance(value, str) and _WARNING_PRODUCT_ID_RE.fullmatch(value) is not None
    )


def is_valid_warning_product_path(path: object) -> bool:
    """Return True only for a bare /products/<product_id> path."""
    return (
        isinstance(path, str) and _WARNING_PRODUCT_PATH_RE.fullmatch(path) is not None
    )


def is_valid_warning_image_url(url: object, api_base: str) -> bool:
    """Return True only for an approved PNG product URL under api_base."""
    if not isinstance(url, str):
        return False
    base = urlsplit(api_base)
    target = urlsplit(url)
    return (
        target.scheme == base.scheme
        and target.netloc == base.netloc
        and not target.query
        and not target.fragment
        and re.fullmatch(
            re.escape(base.path) + rf"/products/{WARNING_PRODUCT_ID_PATTERN}",
            target.path,
        )
        is not None
    )


def parse_retry_after_delay(
    value: str | None,
    now: float,
    *,
    minimum_seconds: float,
    allow_infinite: bool = False,
) -> float:
    """Respect an HTTP Retry-After value without shortening minimum_seconds."""
    minimum = float(minimum_seconds)
    if isinstance(value, str):
        value = value.strip()
        if value.isascii() and value.isdecimal():
            try:
                seconds = float(value)
            except (ValueError, OverflowError):
                seconds = float("inf")
            if math.isfinite(seconds) or allow_infinite:
                return max(minimum, seconds)
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(minimum, date.timestamp() - now)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return minimum


async def read_bounded_response(
    response: aiohttp.ClientResponse,
    *,
    max_bytes: int,
    size_error: str,
    chunk_size: int = 64 * 1024,
) -> bytes:
    """Read an aiohttp response body while enforcing max_bytes."""
    content_length = getattr(response, "content_length", None)
    if content_length is not None and content_length > max_bytes:
        raise ValueError(size_error)
    body = bytearray()
    async for chunk in response.content.iter_chunked(chunk_size):
        if len(body) + len(chunk) > max_bytes:
            raise ValueError(size_error)
        body.extend(chunk)
    return bytes(body)
