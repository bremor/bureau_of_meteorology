"""Optional per-entry enrichment of fresh mapped V2 warning snapshots."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

from .warning_details_api import WarningDetailsApiError
from .warning_mapper import (
    WarningRevision,
    details_match_revision,
    valid_warning_list,
    warning_is_expired,
    warning_revision,
)
from .warning_parser import WarningFields, parse_warning_details

_LOGGER = logging.getLogger(__name__)
MAX_REQUESTS = 4
MAX_REVISIONS = 128
MAX_TEXT_CHARS = 32_768
REFRESH_TIMEOUT = 20
FAILURE_COOLDOWN = 900


def _retry_delay(value: str | None, now: float) -> float:
    """Respect Retry-After without retrying sooner than the default cooldown."""
    if value is not None:
        value = value.strip()
        if value.isascii() and value.isdecimal():
            return max(FAILURE_COOLDOWN, float(value))
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(FAILURE_COOLDOWN, date.timestamp() - now)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return FAILURE_COOLDOWN


def _content_size(fields: WarningFields) -> int:
    """Bound structured content as well as plain text before caching."""
    return sum(
        len(value)
        if isinstance(value, str)
        else len(json.dumps(value, ensure_ascii=False))
        for value in fields.values()
    )


def _apply_fields(warning: dict[str, Any], fields: WarningFields) -> None:
    """Publish independent structured values without overriding base content."""
    if fields:
        warning["enrichment_status"] = "complete"
    for key, value in fields.items():
        warning.setdefault(key, deepcopy(value))


class WarningEnrichment:
    """Cache parsed content for one entry; never schedule or own HTTP sessions.

    The injected fetcher accepts a direct product ID and returns raw details.
    Only an explicitly fresh, authoritative base snapshot may drive requests
    or pruning. Callers must not submit stale or already enriched snapshots.
    """

    def __init__(
        self,
        fetch_details: Callable[[str], Awaitable[dict]],
        *,
        enabled: bool = False,
        image_cache=None,
        monotonic: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], float] = time.time,
    ) -> None:
        self._fetch_details = fetch_details
        self._enabled = enabled
        self._image_cache = image_cache
        self._monotonic = monotonic
        self._wall_time = wall_time
        # Each entry is either parsed fields (including {}) or a retry deadline.
        self._entries: dict[WarningRevision, WarningFields | float] = {}
        self._blocked_until = 0.0
        self._access_denied = False
        self._cursor = 0
        self._lock = asyncio.Lock()

    def _make_room(self) -> bool:
        """Evict a successful entry, never an active failure cooldown."""
        if len(self._entries) < MAX_REVISIONS:
            return True
        for revision, entry in self._entries.items():
            if isinstance(entry, dict):
                del self._entries[revision]
                return True
        return False

    def _failed(self, revision: WarningRevision, error: Exception) -> None:
        """Record a bounded failure without in-cycle retries or sleeping."""
        now = self._monotonic()
        retry_after = (
            error.retry_after if isinstance(error, WarningDetailsApiError) else None
        )
        deadline = now + _retry_delay(retry_after, self._wall_time())
        self._entries[revision] = float(deadline)
        if isinstance(error, WarningDetailsApiError):
            if error.status in (401, 403):
                self._access_denied = True
                _LOGGER.warning("Warning details access denied; enrichment suspended")
            elif error.status in (429, 503):
                self._blocked_until = max(self._blocked_until, deadline)
                _LOGGER.warning("Warning details requests temporarily suspended")
        else:
            # Avoid logging raw payloads or exception messages from external data.
            _LOGGER.debug("Warning enrichment failed: %s", type(error).__name__)

    async def enrich(
        self, snapshot: dict[str, Any], *, fresh: bool = False
    ) -> dict[str, Any]:
        """Return a separate snapshot, preserving all base warning fields.

        No enrichment is attempted by default, for failed updates, malformed
        snapshots or duplicate product IDs. Valid empty lists prune revisions.
        Fresh valid snapshots report complete, unavailable or not_applicable
        per warning only when enrichment is enabled.
        The caller owns the base list, availability and scheduling semantics.
        """
        enriched = deepcopy(snapshot)
        if not self._enabled or not fresh:
            return enriched
        if not (
            isinstance(enriched, dict)
            and isinstance(enriched.get("metadata"), dict)
            and valid_warning_list({"warnings": enriched.get("data")})
        ):
            return enriched
        warnings = enriched["data"]
        for warning in warnings:
            warning["enrichment_status"] = "unavailable"
        if len({warning["id"] for warning in warnings}) != len(warnings):
            return enriched

        async with self._lock:
            await self._enrich_fresh(warnings)
            if self._image_cache is not None:
                try:
                    await self._image_cache.apply(warnings, warning_revision)
                except Exception as error:  # noqa: BLE001
                    # Cache I/O must not suppress usable warning metadata.
                    # Cancellation is a BaseException and still propagates.
                    _LOGGER.warning(
                        "Warning image caching failed: %s", type(error).__name__
                    )
        return enriched

    async def _enrich_fresh(self, warnings: list[dict[str, Any]]) -> None:
        """Prune, apply cached fields and attempt bounded round-robin requests."""
        now = self._wall_time()
        active = {}
        for warning in warnings:
            revision = warning_revision(warning)
            if revision is None or warning_is_expired(warning, now):
                warning["enrichment_status"] = "not_applicable"
            else:
                active[revision] = warning
        start = self._monotonic()
        for revision, entry in list(self._entries.items()):
            if revision not in active or (isinstance(entry, float) and entry <= start):
                del self._entries[revision]

        # Apply cached data before any eviction under capacity pressure.
        for revision, warning in active.items():
            entry = self._entries.get(revision)
            if isinstance(entry, dict):
                _apply_fields(warning, entry)

        revisions = list(active)
        pending = active.keys() - self._entries.keys()
        if not revisions:
            self._cursor = 0
            return
        offset = self._cursor % len(revisions)
        attempts = 0
        for index in range(len(revisions)):
            if (
                attempts >= MAX_REQUESTS
                or self._access_denied
                or self._monotonic() < self._blocked_until
            ):
                break
            remaining = REFRESH_TIMEOUT - (self._monotonic() - start)
            if remaining <= 0:
                break
            position = (offset + index) % len(revisions)
            revision = revisions[position]
            if revision not in pending:
                continue
            warning = active[revision]
            if warning_is_expired(warning, self._wall_time()):
                warning["enrichment_status"] = "not_applicable"
                continue
            if not self._make_room():
                break
            self._cursor = (position + 1) % len(revisions)
            attempts += 1
            try:
                async with asyncio.timeout(remaining):
                    payload = await self._fetch_details(revision[0])
                if not details_match_revision(payload, revision):
                    raise ValueError("Warning details revision mismatch")
                fields = parse_warning_details(payload)
                if _content_size(fields) > MAX_TEXT_CHARS:
                    raise ValueError("Warning enrichment content exceeds size limit")
            except Exception as error:  # noqa: BLE001
                # Optional enrichment must not invalidate base data. Task
                # cancellation is a BaseException and deliberately propagates.
                self._failed(revision, error)
                continue
            if warning_is_expired(warning, self._wall_time()):
                warning["enrichment_status"] = "not_applicable"
                continue
            self._entries[revision] = fields
            _apply_fields(warning, fields)
