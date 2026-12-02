"""Enrich legacy warning lists with revision-aware, optional bulletin data."""

import logging
from copy import deepcopy
from typing import Any

import aiohttp

from .warning_bulletin import BulletinStatus, WarningBulletinFetcher
from .warning_cache import WarningBulletinCache, is_expired, warning_revision
from .warning_images import WarningImageCache
from .warning_parser import ENRICHMENT_FIELDS, parse_warning_bulletin

_LOGGER = logging.getLogger(__name__)


def _matching_revision(warning: dict[str, Any], bulletin: dict[str, Any]) -> bool:
    """Require matching issue times before attaching bulletin text."""
    issue_time = warning.get("issue_time")
    return (
        isinstance(issue_time, str)
        and bool(issue_time.strip())
        and bulletin["data"].get("issue_time") == issue_time
    )


async def async_enrich_warnings(
    session: aiohttp.ClientSession,
    payload: dict[str, Any],
    cache: WarningBulletinCache | None = None,
    image_cache: WarningImageCache | None = None,
) -> dict[str, Any]:
    """Add parsed fields to a copy of a legacy warning list, sequentially.

    The collector owns the cache across refreshes. A caller without a cache
    gets a single-cycle cache. Existing keys always take precedence.
    Unsupported envelopes and non-object entries are left intact.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return payload

    if cache is None:
        cache = WarningBulletinCache()
    async with cache.lock:
        enriched = deepcopy(payload)
        now = cache.wall_time()
        active = {
            revision
            for warning in enriched["data"]
            if isinstance(warning, dict)
            and not is_expired(warning, now)
            and (revision := warning_revision(warning)) is not None
        }
        cache.prune(active)
        if image_cache is not None:
            image_cache.prune(active)
        fetcher = WarningBulletinFetcher(session)
        for warning in enriched["data"]:
            if not isinstance(warning, dict):
                continue
            status = "not_applicable"
            if warning.get("id") is not None and not is_expired(warning, now):
                status = "unavailable"
                revision = warning_revision(warning)
                if revision is not None:
                    fields = cache.fields.get(revision)
                    if fields is None and cache.can_request(revision):
                        try:
                            candidates: list[str] = []
                            result = await fetcher.async_fetch(revision[0])
                            if (
                                result.status is BulletinStatus.SUCCESS
                                and result.payload is not None
                                and _matching_revision(warning, result.payload)
                            ):
                                fields = parse_warning_bulletin(result.payload)
                                if image_cache is not None:
                                    candidates = await image_cache.async_discover(result.payload)
                                    image_cache.remember(revision, candidates)
                            if fields is not None and (fields or candidates):
                                cache.store(revision, fields)
                            else:
                                cache.failed(revision, result)
                        except Exception:
                            # Cancellation is a BaseException and propagates.
                            _LOGGER.exception("Unable to enrich warning bulletin")
                            cache.failed(revision)
                    if fields:
                        for key in ENRICHMENT_FIELDS:
                            if key in fields:
                                warning.setdefault(key, deepcopy(fields[key]))
                        status = "complete"
            warning.setdefault("enrichment_status", status)
        if image_cache is not None:
            try:
                await image_cache.async_refresh(session, active, cache)
                for original, warning in zip(
                    payload["data"], enriched["data"], strict=True
                ):
                    if not isinstance(warning, dict) or is_expired(warning, now):
                        continue
                    revision = warning_revision(warning)
                    if revision is not None and (urls := image_cache.urls(revision)):
                        warning.setdefault("image_urls", urls)
                        warning.setdefault("image_url", urls[0])
                        if (
                            warning.get("enrichment_status") == "unavailable"
                            and "enrichment_status" not in original
                        ):
                            warning["enrichment_status"] = "complete"
            except Exception:
                _LOGGER.exception("Unable to enrich warning images")
        return enriched
