"""Enrich legacy warning lists without changing the underlying warning data.

Only used by offline replay until the request lifecycle is implemented and
permission to retrieve bulletins is established.
"""

import logging
from copy import deepcopy
from typing import Any

import aiohttp

from .warning_bulletin import BulletinStatus, WarningBulletinFetcher
from .warning_parser import parse_warning_bulletin

_LOGGER = logging.getLogger(__name__)


def _matching_revision(warning: dict[str, Any], bulletin: dict[str, Any]) -> bool:
    """Require matching issue times before attaching bulletin text.

    Both legacy formats document the issue time in their data object. Do not
    attach unverified content if either revision is absent or differs.
    """
    issue_time = warning.get("issue_time")
    return (
        isinstance(issue_time, str)
        and bool(issue_time.strip())
        and bulletin["data"].get("issue_time") == issue_time
    )


async def async_enrich_warnings(
    session: aiohttp.ClientSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Add parsed fields to a copy of a legacy warning list, sequentially.

    Existing keys always take precedence. Failed or unrecognised bulletins
    must not change warning identity, count or collector refresh success.
    Unsupported envelopes and non-object entries are left intact.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return payload

    enriched = deepcopy(payload)
    fetcher = WarningBulletinFetcher(session)
    for warning in enriched["data"]:
        if not isinstance(warning, dict):
            continue
        warning_id = warning.get("id")
        issue_time = warning.get("issue_time")
        status = "not_applicable"
        if warning_id is not None:
            status = "unavailable"
            if isinstance(issue_time, str) and issue_time.strip():
                try:
                    result = await fetcher.async_fetch(warning_id)
                    if (
                        result.status is BulletinStatus.SUCCESS
                        and result.payload is not None
                        and _matching_revision(warning, result.payload)
                    ):
                        fields = parse_warning_bulletin(result.payload)
                        if fields:
                            for key in ("summary", "weather_situation"):
                                if key in fields:
                                    warning.setdefault(key, fields[key])
                            status = "complete"
                except Exception:
                    # Enrichment is optional: isolate even unexpected bulletin
                    # processing errors from the primary warning refresh.
                    # Cancellation is a BaseException and propagates normally.
                    _LOGGER.exception("Unable to enrich warning bulletin")
        warning.setdefault("enrichment_status", status)
    return enriched
