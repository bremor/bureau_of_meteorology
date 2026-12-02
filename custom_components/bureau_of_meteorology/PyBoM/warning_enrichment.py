"""Enrich BOM warning-list entries with cached individual bulletins."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any, TypedDict

import aiohttp

from .warning_bulletin import (
    WarningBulletinError,
    async_get_warning_bulletin,
)

_LOGGER = logging.getLogger(__name__)
_MAX_CONCURRENT_REQUESTS = 3
_UNVERSIONED_TTL = 300
_DETAIL_FIELDS = ("summary", "weather_situation", "warning_url")


class _PublicBulletin(TypedDict, total=False):
    """Only populated text fields safe to publish and cache."""

    summary: str
    weather_situation: str
    warning_url: str


@dataclass(frozen=True)
class _CachedBulletin:
    """Store successful details and their retrieval time."""

    detail: _PublicBulletin
    fetched_at: float


def _same_issue(left: object, right: str) -> bool:
    """Compare equivalent ISO timestamps, with exact-match fallback."""
    if not isinstance(left, str):
        return False
    try:
        return datetime.fromisoformat(left) == datetime.fromisoformat(right)
    except ValueError:
        return left == right


def _is_active(warning: Mapping[str, Any], now: datetime) -> bool:
    """Skip known inactive warnings without altering the original list."""
    if warning.get("phase") in ("cancelled", "expired"):
        return False
    expiry = warning.get("expiry_time")
    if isinstance(expiry, str):
        try:
            expires_at = datetime.fromisoformat(expiry)
        except ValueError:
            return True
        if expires_at.tzinfo is not None:
            return expires_at > now
    return True


class WarningEnricher:
    """Cache bulletins for one collector; publish only current revisions."""

    def __init__(self) -> None:
        """Initialize the instance cache and concurrency controls."""
        self._cache: dict[tuple[str, str], _CachedBulletin] = {}
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(_MAX_CONCURRENT_REQUESTS)

    async def _async_fetch(
        self, session: aiohttp.ClientSession, warning_id: str, issue_time: object
    ) -> _CachedBulletin | None:
        """Retrieve details without letting an expected failure abort the list."""
        async with self._semaphore:
            try:
                detail = await async_get_warning_bulletin(session, warning_id)
            except WarningBulletinError as err:
                _LOGGER.debug("Unable to enrich BOM warning %s: %s", warning_id, err)
                return None
        # The list and detail can be briefly out of sync at an update boundary.
        # Do not associate a newer or older bulletin with this list revision.
        if (
            issue_time
            and detail["issue_time"]
            and not _same_issue(issue_time, detail["issue_time"])
        ):
            _LOGGER.debug("BOM bulletin revision mismatch for %s", warning_id)
            return None
        public = _PublicBulletin()
        # Only publish nonempty optional values; never publish raw HTML.
        if summary := detail.get("summary"):
            public["summary"] = summary
        if situation := detail.get("weather_situation"):
            public["weather_situation"] = situation
        if warning_url := detail.get("warning_url"):
            public["warning_url"] = warning_url
        return _CachedBulletin(public, monotonic())

    async def async_enrich(
        self, session: aiohttp.ClientSession, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Return an enriched copy of a successful legacy warning-list response.

        Never pass an error response or a previously enriched payload here.
        Missing or invalid data must remain the collector's responsibility.
        """
        warnings = payload.get("data")
        if not isinstance(warnings, list) or any(
            not isinstance(warning, dict) for warning in warnings
        ):
            return payload

        async with self._lock:
            now = datetime.now(UTC)
            current_time = monotonic()
            keys: list[tuple[str, str] | None] = []
            pending: dict[tuple[str, str], object] = {}
            active_cache: dict[tuple[str, str], _CachedBulletin] = {}

            for warning in warnings:
                warning_id = warning.get("id")
                if (
                    not isinstance(warning_id, str)
                    or not warning_id
                    or not _is_active(warning, now)
                ):
                    keys.append(None)
                    continue

                # The legacy list exposes issue_time, not a guaranteed revision ID.
                # Include all original fields to detect changes at the same issue time.
                revision = json.dumps(warning, sort_keys=True, separators=(",", ":"))
                key = (warning_id, revision)
                keys.append(key)
                cached = self._cache.get(key)
                if cached is not None and (
                    warning.get("issue_time")
                    or current_time - cached.fetched_at < _UNVERSIONED_TTL
                ):
                    active_cache[key] = cached
                else:
                    pending[key] = warning.get("issue_time")

            if pending:
                results = await asyncio.gather(
                    *(
                        self._async_fetch(session, key[0], issue_time)
                        for key, issue_time in pending.items()
                    )
                )
                for key, result in zip(pending, results, strict=True):
                    if result is not None:
                        active_cache[key] = result

            enriched = []
            for warning, key in zip(warnings, keys, strict=True):
                item = warning.copy()
                cached = active_cache.get(key) if key is not None else None
                if not _is_active(warning, now):
                    item["enrichment_status"] = "not_applicable"
                elif cached is None:
                    item["enrichment_status"] = "unavailable"
                else:
                    item["enrichment_status"] = "complete"
                    for field in _DETAIL_FIELDS:
                        if field in cached.detail:
                            # Preserve any original warning-list attributes.
                            item.setdefault(field, cached.detail[field])
                enriched.append(item)

            # Replace the cache only after a successful list refresh; this prunes
            # removed, inactive and superseded warning revisions.
            self._cache = active_cache
            return {**payload, "data": enriched}
