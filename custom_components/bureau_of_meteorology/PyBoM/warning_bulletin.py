"""Retrieve individual warning bulletins using a caller-owned HTTP session.

This helper is not connected to the collector refresh. Live use requires a
permitted data source and the request scheduling controls from later stages.
"""

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

import aiohttp

URL_WARNING_BULLETIN = "https://api.weather.bom.gov.au/v1/warnings/"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
_WARNING_ID = re.compile(r"[A-Za-z0-9_\-]{1,128}")


class BulletinStatus(str, Enum):
    """Outcome of a bulletin request."""

    SUCCESS = "success"
    INVALID_ID = "invalid_id"
    NOT_FOUND = "not_found"
    ACCESS_DENIED = "access_denied"
    RATE_LIMITED = "rate_limited"
    HTTP_ERROR = "http_error"
    TRANSPORT_ERROR = "transport_error"
    TIMEOUT = "timeout"
    INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True)
class BulletinResult:
    """Validated bulletin or controlled failure, without parsing its message."""

    status: BulletinStatus
    payload: dict[str, Any] | None = None
    http_status: int | None = None
    retry_after: str | None = None


class WarningBulletinFetcher:
    """Retrieve bulletins sequentially during one collector refresh cycle.

    The caller owns the session and must not run requests concurrently. A 403
    or 429 stops further requests through this instance. The caller must also
    honour Retry-After and access restrictions across cycles before live use.
    No retries, persistent caching or session creation occur here.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Use the collector's existing HTTP session."""
        self._session = session
        self._blocked: BulletinResult | None = None

    async def async_fetch(self, warning_id: str) -> BulletinResult:
        """Return the legacy bulletin envelope after validating its identity."""
        if self._blocked is not None:
            return self._blocked
        if not isinstance(warning_id, str) or not _WARNING_ID.fullmatch(warning_id):
            return BulletinResult(BulletinStatus.INVALID_ID)

        try:
            async with self._session.get(
                URL_WARNING_BULLETIN + warning_id,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as response:
                status = response.status
                if status in (403, 429):
                    self._blocked = BulletinResult(
                        BulletinStatus.ACCESS_DENIED
                        if status == 403
                        else BulletinStatus.RATE_LIMITED,
                        http_status=status,
                        retry_after=response.headers.get("Retry-After"),
                    )
                    return self._blocked
                if status == 404:
                    return BulletinResult(BulletinStatus.NOT_FOUND, http_status=status)
                if status != 200:
                    return BulletinResult(
                        BulletinStatus.HTTP_ERROR,
                        http_status=status,
                        retry_after=response.headers.get("Retry-After"),
                    )
                try:
                    payload = await response.json()
                except (aiohttp.ContentTypeError, ValueError):
                    return BulletinResult(
                        BulletinStatus.INVALID_RESPONSE, http_status=status
                    )
                if not _valid_bulletin(payload, warning_id):
                    return BulletinResult(
                        BulletinStatus.INVALID_RESPONSE, http_status=status
                    )
                return BulletinResult(
                    BulletinStatus.SUCCESS, payload=payload, http_status=status
                )
        except TimeoutError:
            return BulletinResult(BulletinStatus.TIMEOUT)
        except aiohttp.ClientError:
            return BulletinResult(BulletinStatus.TRANSPORT_ERROR)


def _valid_bulletin(payload: Any, warning_id: str) -> bool:
    """Check the documented envelope, requested ID and nonempty message."""
    if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict):
        return False
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("id") != warning_id:
        return False
    message = data.get("message")
    return isinstance(message, str) and bool(message.strip())
