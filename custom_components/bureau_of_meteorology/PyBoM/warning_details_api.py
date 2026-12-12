"""Bounded transport for V2 warning details, independent of content parsing."""

from __future__ import annotations

import json
import re

import aiohttp

from .api_client import API_BASE, DEFAULT_HEADERS, BoMApiError

WARNING_DETAILS_TIMEOUT = aiohttp.ClientTimeout(total=15)
WARNING_DETAILS_MAX_BYTES = 4 * 1024 * 1024
_WARNING_PRODUCT_ID = re.compile(r"ID[A-Z][0-9]{5}")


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
    if not isinstance(product_id, str) or not _WARNING_PRODUCT_ID.fullmatch(product_id):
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
        if (
            response.content_length is not None
            and response.content_length > WARNING_DETAILS_MAX_BYTES
        ):
            raise ValueError("Warning details response exceeds size limit")

        body = bytearray()
        async for chunk in response.content.iter_chunked(64 * 1024):
            if len(body) + len(chunk) > WARNING_DETAILS_MAX_BYTES:
                raise ValueError("Warning details response exceeds size limit")
            body.extend(chunk)

    try:
        payload = json.loads(body, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise ValueError("Invalid warning details JSON") from None
    if not isinstance(payload, dict):
        raise TypeError("Warning details response is not a JSON object")
    return payload
