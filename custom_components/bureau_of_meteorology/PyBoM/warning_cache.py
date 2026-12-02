"""Per-collector, in-memory warning bulletin cache and request controls."""

import asyncio
import logging
import math
import time
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from .warning_bulletin import BulletinResult, BulletinStatus
from .warning_parser import WarningFields

_LOGGER = logging.getLogger(__name__)

FAILURE_COOLDOWN = 900  # Seconds; never retry a failed revision in the same cycle.
Revision = tuple[str, str]


def warning_revision(warning: dict[str, Any]) -> Revision | None:
    """Identify a warning revision without guessing missing identifiers."""
    warning_id = warning.get("id")
    issue_time = warning.get("issue_time")
    if (
        isinstance(warning_id, str)
        and warning_id.strip()
        and isinstance(issue_time, str)
        and issue_time.strip()
    ):
        return warning_id, issue_time
    return None


def is_expired(warning: dict[str, Any], now: float) -> bool:
    """Only treat a valid timezone-aware expiry as authoritative."""
    try:
        expiry = datetime.fromisoformat(warning.get("expiry_time"))
        return expiry.tzinfo is not None and expiry.timestamp() <= now
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def retry_delay(value: str | None, now: float) -> float:
    """Respect delta-seconds or HTTP-date; use a safe minimum cooldown."""
    if value is None:
        return FAILURE_COOLDOWN
    value = value.strip()
    if value.isascii() and value.isdecimal():
        # A huge but valid delay must not accidentally trigger an early retry.
        try:
            delay = float(value)
        except (ValueError, OverflowError):
            delay = math.inf
        return max(FAILURE_COOLDOWN, delay)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=UTC)
        return max(FAILURE_COOLDOWN, date.timestamp() - now)
    except (TypeError, ValueError, OverflowError, OSError):
        return FAILURE_COOLDOWN


class WarningBulletinCache:
    """Store only parsed fields and retry state, not raw bulletin responses.

    Access denial is sticky for this collector's lifetime. Rate limits apply
    to every bulletin ID, even when the warning list becomes empty. The lock
    serialises enrichment work on this collector, including concurrent callers.
    """

    def __init__(
        self,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], float] = time.time,
    ) -> None:
        self.lock = asyncio.Lock()
        self.monotonic = monotonic
        self.wall_time = wall_time
        self.fields: dict[Revision, WarningFields] = {}
        self.retry_at: dict[Revision, float] = {}
        self.blocked_until = 0.0
        self.access_denied = False

    def prune(self, active: set[Revision]) -> None:
        """Remove resolved, expired and superseded revisions."""
        for mapping in (self.fields, self.retry_at):
            for key in mapping.keys() - active:
                del mapping[key]

    def can_request(self, revision: Revision) -> bool:
        """Check both endpoint-wide restrictions and per-revision cooldown."""
        now = self.monotonic()
        return (
            not self.access_denied
            and now >= self.blocked_until
            and now >= self.retry_at.get(revision, 0.0)
        )

    def store(self, revision: Revision, fields: WarningFields) -> None:
        """Store independent parsed fields for this exact revision."""
        self.fields[revision] = deepcopy(fields)
        self.retry_at.pop(revision, None)

    def failed(self, revision: Revision, result: BulletinResult | None = None) -> None:
        """Record a failure without retrying or sleeping inside the refresh."""
        now = self.monotonic()
        delay = retry_delay(result.retry_after if result else None, self.wall_time())
        self.retry_at[revision] = now + delay
        if result is None:
            return
        if result.status is BulletinStatus.ACCESS_DENIED:
            self.access_denied = True
            _LOGGER.warning("Bulletin access denied; suspended for this collector instance")
        elif result.status is BulletinStatus.RATE_LIMITED or (
            result.http_status == 503 and result.retry_after is not None
        ):
            self.blocked_until = max(self.blocked_until, now + delay)
            _LOGGER.warning("Bulletin requests suspended for %s seconds (HTTP %s)", delay, result.http_status)
