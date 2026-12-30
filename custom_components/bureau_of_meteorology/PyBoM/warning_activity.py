"""Select active coordinate warnings without changing the authoritative list."""

from typing import Any

from .warning_mapper import valid_warning_list, warning_is_expired

_CANCELLATION_VALUES = {"cancel", "cancelled", "canceled", "cancellation"}


def _is_cancelled(warning: dict[str, Any]) -> bool:
    """Exclude only conclusively cancelled products, not mixed hazards."""
    severity = warning.get("severity_code")
    values = severity if isinstance(severity, list) else [severity]
    codes = [
        value.strip().upper()
        for value in values
        if isinstance(value, str) and value.strip()
    ]
    if any(code != "CAN" for code in codes):
        return False
    if codes and len(codes) == len(values):
        return True
    return any(
        isinstance(value, str) and value.strip().casefold() in _CANCELLATION_VALUES
        for value in (warning.get("phase"), warning.get("issue_type"))
    )


def active_warnings(warnings: object, now: float) -> list[dict[str, Any]] | None:
    """Return active records in source order, or None for an invalid list.

    The returned records are read-only inputs for downstream transforms. Missing
    expiry, final phase and unknown severity do not establish an all-clear.
    Duplicate IDs are preserved, matching the authoritative list contract.
    """
    if not isinstance(warnings, list):
        return None
    if not valid_warning_list({"warnings": warnings}):
        return None
    return [
        warning
        for warning in warnings
        if not warning_is_expired(warning, now) and not _is_cancelled(warning)
    ]
