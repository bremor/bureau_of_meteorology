"""Bounded transport for V2 warning details, independent of content parsing."""

from __future__ import annotations

import json

import aiohttp

from .api_common import API_BASE, DEFAULT_HEADERS, BoMApiError
from .warning_common import (
    is_valid_warning_image_url,
    is_valid_warning_product_id,
    read_bounded_response,
)
from .warning_images import IMAGE_DOWNLOAD_TIMEOUT_SECONDS, MAX_IMAGE_BYTES

WARNING_DETAILS_TIMEOUT = aiohttp.ClientTimeout(total=15)
WARNING_DETAILS_MAX_BYTES = 4 * 1024 * 1024


class WarningDetailsApiError(BoMApiError):
    """Warning details HTTP failure with optional Retry-After metadata."""

    def __init__(
        self, status: int, url: str, *, retry_after: str | None = None
    ) -> None:
        super().__init__(status, url)
        self.retry_after = retry_after


def _reject_json_constant(value: str) -> None:
    """Reject non-standard JSON constants accepted by the standard decoder."""
    raise ValueError(f"Invalid JSON constant: {value}")


async def fetch_warning_details(
    session: aiohttp.ClientSession, product_id: str
) -> dict:
    """Fetch one raw warning details object using the existing session.

    Accept only observed direct product IDs. No application-level retries
    or redirects. The caller must enforce access restrictions, Retry-After,
    request budgets and revision validation before enabling live use.
    """
    if not is_valid_warning_product_id(product_id):
        raise ValueError("Invalid warning product ID")

    url = f"{API_BASE}/warnings/warning/{product_id}"
    async with session.get(
        url,
        headers={**DEFAULT_HEADERS, "Accept-Encoding": "identity"},
        timeout=WARNING_DETAILS_TIMEOUT,
        allow_redirects=False,
        auto_decompress=False,
        raise_for_status=False,
    ) as response:
        if response.status != 200:
            raise WarningDetailsApiError(
                response.status,
                url,
                retry_after=response.headers.get("Retry-After"),
            )
        content_type = response.content_type
        if content_type != "application/json" and not (
            content_type.startswith("application/") and content_type.endswith("+json")
        ):
            raise ValueError("Warning details response is not JSON")
        if (
            response.headers.get("Content-Encoding", "identity").strip().lower()
            != "identity"
        ):
            raise ValueError("Unsupported warning details content encoding")
        body = await read_bounded_response(
            response,
            max_bytes=WARNING_DETAILS_MAX_BYTES,
            size_error="Warning details response exceeds size limit",
        )

    try:
        payload = json.loads(body, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise ValueError("Invalid warning details JSON") from None
    if not isinstance(payload, dict):
        raise TypeError("Warning details response is not a JSON object")
    return payload


async def fetch_warning_image(session: aiohttp.ClientSession, url: str) -> bytes:
    """Retrieve only approved PNG product routes, without redirects."""
    if not is_valid_warning_image_url(url, API_BASE):
        raise ValueError("Invalid image product URL")
    async with session.get(
        url,
        headers={**DEFAULT_HEADERS, "Accept-Encoding": "identity"},
        timeout=aiohttp.ClientTimeout(total=IMAGE_DOWNLOAD_TIMEOUT_SECONDS),
        allow_redirects=False,
        auto_decompress=False,
        raise_for_status=False,
    ) as response:
        if response.status != 200:
            raise WarningDetailsApiError(
                response.status, url, retry_after=response.headers.get("Retry-After")
            )
        if (
            response.content_type != "image/png"
            or response.headers.get("Content-Encoding", "identity").lower()
            != "identity"
        ):
            raise ValueError("Invalid image response")
        return await read_bounded_response(
            response,
            max_bytes=MAX_IMAGE_BYTES,
            size_error="Image too large",
        )
