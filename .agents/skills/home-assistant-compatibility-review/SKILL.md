---
name: home-assistant-compatibility-review
description: Review Home Assistant integration changes for compatibility across config flows, entry migration, reload and entity/device registries. Use when changing configuration, entity names or IDs, sensor selection, or integration setup.
---

# Home Assistant compatibility review

Review the actual change and its base branch before tracing affected paths.
For steps 1–3, trace only files or behaviors touched directly or transitively by
the change; state in one line why each skipped step was skipped.
Unless asked to implement a fix, do not modify or create repository files except
test or lint caches; you may run the checks in step 5. Report actionable findings
with file and line references.

1. Trace initial and options flows in
   `custom_components/bureau_of_meteorology/config_flow.py`, configuration
   keys in `const.py`, and the corresponding `strings.json` and
   `translations/en.json` entries. Check saved options take precedence over
   original entry data, and that unchanged settings retain their defaults.
2. Trace config entry migration, setup, reload and unload in `__init__.py`.
   Check existing entries remain usable, setup failures signal readiness
   correctly, and per-entry collector/coordinator state is managed consistently.
3. Trace affected entity creation in `sensor.py` and `weather.py` through
   entity and device registry cleanup. Compare unique IDs and device identifiers
   before and after the change; ensure reload removes only obsolete entities
   and does not orphan or delete still-used devices, including disabled entities.
4. Where data or availability is affected, inspect `PyBoM/new_collector.py`
   and `conditions.py`: cached data alone must not imply a successful refresh,
   and condition fallback must respect data freshness and location timezone.
5. Run focused existing tests relevant to the change, such as
   `tests/test_config_flow.py`, `tests/test_setup_entry.py`,
   `tests/test_device_registry_remove_empty.py`, `tests/test_entity_payloads.py`,
   or `tests/test_condition_fallback.py`, with
   `uv run --locked python -m pytest -q <test paths>`. For fixes, add regression tests for
   the affected upgrade or reload path and run changed-file Ruff checks per
   `AGENTS.md`. Report checks not run and any compatibility uncertainty.
