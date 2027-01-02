"""Maintenance notices use stable, scoped Home Assistant Repairs IDs."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from custom_components.bureau_of_meteorology import user_notices as notices
from custom_components.bureau_of_meteorology.const import DOMAIN


@pytest.fixture
def registry(monkeypatch):
    issues = {}

    def create(_hass, domain, issue_id, **kwargs):
        issues[domain, issue_id] = kwargs

    def delete(_hass, domain, issue_id):
        issues.pop((domain, issue_id), None)

    monkeypatch.setattr(notices.ir, "async_create_issue", MagicMock(side_effect=create))
    monkeypatch.setattr(notices.ir, "async_delete_issue", MagicMock(side_effect=delete))
    return issues


def test_publish_update_and_clear_scoped_notices(registry):
    hass = object()
    notices.async_publish_notice(hass, "migration", entry_id="first")
    notices.async_publish_notice(hass, "migration", entry_id="second")
    notices.async_publish_notice(hass, "migration")
    notices.async_publish_notice(
        hass, "migration", entry_id="first", placeholders={"entity_id": "weather.new"}
    )
    assert len(registry) == 3
    assert registry[DOMAIN, "migration_first"] == {
        "is_fixable": False,
        "severity": notices.ir.IssueSeverity.WARNING,
        "translation_key": "migration",
        "translation_placeholders": {"entity_id": "weather.new"},
    }
    notices.async_clear_notice(hass, "migration", entry_id="first")
    assert set(registry) == {(DOMAIN, "migration_second"), (DOMAIN, "global_migration")}
    notices.async_clear_notice(hass, "migration")
    assert set(registry) == {(DOMAIN, "migration_second")}


def test_release_defined_notices_reconcile_without_touching_entry_notices(
    registry, monkeypatch
):
    hass = object()
    notices.async_publish_notice(hass, "resolved")
    notices.async_publish_notice(hass, "resolved", entry_id="entry")
    monkeypatch.setattr(notices, "RETIRED_GLOBAL_NOTICES", ("resolved", "known_issue"))
    monkeypatch.setattr(
        notices, "GLOBAL_NOTICES", {"known_issue": notices.ir.IssueSeverity.ERROR}
    )
    notices.async_setup_global_notices(hass)
    notices.async_setup_global_notices(hass)
    assert set(registry) == {
        (DOMAIN, "resolved_entry"),
        (DOMAIN, "global_known_issue"),
    }
    assert registry[DOMAIN, "global_known_issue"]["severity"] == (
        notices.ir.IssueSeverity.ERROR
    )


def test_default_catalog_does_not_publish_unrelated_notices(registry):
    notices.async_setup_global_notices(object())
    assert not registry


def test_notice_translations_match():
    root = Path(notices.__file__).parent
    strings = json.loads((root / "strings.json").read_text())["issues"]
    english = json.loads((root / "translations/en.json").read_text())["issues"]
    assert strings["hourly_weather_deprecated"] == english["hourly_weather_deprecated"]
    for key in notices.GLOBAL_NOTICES:
        assert strings[key] == english[key]


def test_hourly_removal_date_is_conditional():
    root = Path(notices.__file__).parent
    strings = json.loads((root / "strings.json").read_text())["issues"]
    message = strings["hourly_weather_deprecated"]["description"]
    readme = (root.parents[1] / "README.md").read_text()
    for text in (message, " ".join(readme.replace(">", "").split())):
        assert "30 June 2027" in text
        assert "proposed earliest removal date" in text
        assert "six calendar months' notice" in text
        assert "will be postponed" in text
