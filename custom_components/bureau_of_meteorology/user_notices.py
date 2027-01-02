"""Publish integration maintenance notices through Home Assistant Repairs.

These notices are separate from meteorological warnings. IDs are stable so
Home Assistant can retain ignored status; changing a notice's meaning requires
a new ID. No remote content is fetched.
"""

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

# Release-defined notices that apply to the entire integration. Add a matching
# issues translation in strings.json and translations/en.json for each ID.
GLOBAL_NOTICES: dict[str, ir.IssueSeverity] = {}
RETIRED_GLOBAL_NOTICES: tuple[str, ...] = ()


def _issue_id(notice_id: str, entry_id: str | None) -> str:
    if entry_id is None:
        return f"global_{notice_id}"
    return f"{notice_id}_{entry_id}"


@callback
def async_publish_notice(
    hass: HomeAssistant,
    notice_id: str,
    *,
    entry_id: str | None = None,
    severity: ir.IssueSeverity = ir.IssueSeverity.WARNING,
    placeholders: dict[str, str] | None = None,
) -> None:
    """Create or update a translated, non-fixable maintenance notice."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(notice_id, entry_id),
        is_fixable=False,
        severity=severity,
        translation_key=notice_id,
        translation_placeholders=placeholders,
    )


@callback
def async_clear_notice(
    hass: HomeAssistant, notice_id: str, *, entry_id: str | None = None
) -> None:
    """Remove only the specified notice and scope."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(notice_id, entry_id))


@callback
def async_setup_global_notices(hass: HomeAssistant) -> None:
    """Reconcile release-defined notices once at integration setup."""
    for notice_id in RETIRED_GLOBAL_NOTICES:
        if notice_id not in GLOBAL_NOTICES:
            async_clear_notice(hass, notice_id)
    for notice_id, severity in GLOBAL_NOTICES.items():
        async_publish_notice(hass, notice_id, severity=severity)
