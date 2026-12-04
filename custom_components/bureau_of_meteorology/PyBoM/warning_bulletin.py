"""Retrieve and cache optional warning text using the collector's session."""

import asyncio
import json
import logging
import re
import time
from copy import deepcopy
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import aiohttp

from .warning_parser import parse_warning_bulletin

_LOGGER = logging.getLogger(__name__)
URL_WARNING_BULLETIN = "https://api.weather.bom.gov.au/v1/warnings/"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
FAILURE_COOLDOWN = 900
MAX_REVISIONS = 128
MAX_REQUESTS = 4
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_WARNING_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _revision(warning):
    warning_id, issued = warning.get("id"), warning.get("issue_time")
    if (
        isinstance(warning_id, str)
        and _WARNING_ID.fullmatch(warning_id)
        and isinstance(issued, str)
        and issued.strip()
        and len(issued) <= 128
    ):
        return warning_id, issued
    return None


def _expired(warning):
    try:
        expiry = datetime.fromisoformat(warning.get("expiry_time"))
        return expiry.tzinfo is not None and expiry.timestamp() <= time.time()
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def _retry_delay(value):
    if value:
        value = value.strip()
        if value.isascii() and value.isdecimal():
            return max(FAILURE_COOLDOWN, float(value))
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(FAILURE_COOLDOWN, date.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return FAILURE_COOLDOWN


def _parse_response(raw, revision):
    """Validate the response envelope and exact revision before parsing."""
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict):
        return None
    data = payload.get("data")
    if (
        not isinstance(data, dict)
        or (data.get("id"), data.get("issue_time")) != revision
        or not isinstance(data.get("message"), str)
        or not data["message"].strip()
    ):
        return None
    return parse_warning_bulletin(payload)


class WarningBulletins:
    """Per-collector parsed fields and request controls; no independent polling."""

    def __init__(self):
        self._fields = {}
        self._retry_at = {}
        self._blocked_until = 0.0

    async def _fetch(self, session, revision):
        """Request once; never retry, redirect or sleep during a refresh."""
        delay = FAILURE_COOLDOWN
        try:
            async with session.get(
                URL_WARNING_BULLETIN + revision[0],
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    self._blocked_until = float("inf")
                    _LOGGER.warning(
                        "Warning bulletin access denied; requests suspended"
                    )
                    return None, delay
                if response.status != 200:
                    retry_after = response.headers.get("Retry-After")
                    delay = _retry_delay(retry_after)
                    if response.status == 429 or (
                        response.status == 503 and retry_after
                    ):
                        self._blocked_until = time.monotonic() + delay
                        _LOGGER.warning(
                            "Warning bulletin requests temporarily suspended"
                        )
                    return None, delay
                if not (
                    response.content_type == "application/json"
                    or response.content_type.endswith("+json")
                ):
                    return None, delay
                raw = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                        return None, delay
                    raw.extend(chunk)
            return await asyncio.to_thread(_parse_response, raw, revision), delay
        except (aiohttp.ClientError, TimeoutError, ValueError, RecursionError):
            return None, delay

    async def enrich(self, session, payload, *, allow_requests=True):
        """Add only missing text fields; keep base records and order unchanged."""
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            return payload
        # The collector's existing throttled refresh serialises calls. Cache
        # only the first bounded set of current revisions, never raw bulletins.
        output = deepcopy(payload)
        active = {}
        for warning in output["data"]:
            if isinstance(warning, dict) and not _expired(warning):
                revision = _revision(warning)
                if revision is not None and (
                    revision in active or len(active) < MAX_REVISIONS
                ):
                    active.setdefault(revision, []).append(warning)
        for mapping in (self._fields, self._retry_at):
            for key in mapping.keys() - active.keys():
                del mapping[key]

        requests = 0
        for revision, warnings in active.items():
            fields = self._fields.get(revision)
            now = time.monotonic()
            if (
                fields is None
                and allow_requests
                and requests < MAX_REQUESTS
                and now >= self._blocked_until
                and now >= self._retry_at.get(revision, 0.0)
            ):
                requests += 1
                try:
                    fields, delay = await self._fetch(session, revision)
                except Exception:  # noqa: BLE001 - isolate optional enrichment failures.
                    _LOGGER.warning("Unable to enrich warning bulletin")
                    fields, delay = None, FAILURE_COOLDOWN
                if fields is None:
                    self._retry_at[revision] = time.monotonic() + delay
                else:
                    self._fields[revision] = fields
                    self._retry_at.pop(revision, None)
            if fields:
                for warning in warnings:
                    for key, value in fields.items():
                        warning.setdefault(key, value)
        return output
