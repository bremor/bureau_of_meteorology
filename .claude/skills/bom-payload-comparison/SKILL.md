---
name: bom-payload-comparison
description: Compare Bureau of Meteorology API payloads or HAR captures with integration sensor and weather output. Use for data-mapping discrepancies, forecast rounding, missing values, or regressions against BoM.
---

# BoM payload comparison

1. Establish the affected location, endpoint, observation or forecast time,
   expected displayed value, and source of that expectation. Prefer supplied
   captures or existing mocked fixtures; do not assume live BoM access works.
   HAR files may contain credentials, cookies, or location data: inspect only
   the necessary response bodies, do not upload them, and do not commit a raw
   capture. If a capture is missing or incomplete, report that limitation.
2. Trace the relevant data through
   `custom_components/bureau_of_meteorology/PyBoM/api_client.py`
   (`NewApiPayloadMapper`), `new_collector.py`, and the consuming `sensor.py`
   or `weather.py`. For warnings also inspect `PyBoM/warning_mapper.py`.
   Compare the same location, units, timestamps, timezone, and forecast period;
   distinguish raw API data from BoM's displayed values.
3. Check missing or stale data and conversions. Forecast temperatures use
   `_round_forecast_temperature`; observations retain their own precision.
   For rounding changes check positive and negative values and tie cases against
   evidence, not an assumed language-default rounding rule. Preserve cache,
   refresh-success, and availability semantics when relevant.
4. Report the source field, mapping, actual and expected output, and any
   uncertainty. If a fix is requested, add focused mocked regression cases to
   the existing `tests/test_api_client.py`, `tests/test_new_collector.py`, or
   entity tests as appropriate. Run the affected tests with
   `uv run --locked pytest -q <test paths>` and changed-file Ruff checks per
   `AGENTS.md`. Never include sensitive capture contents in fixtures or output.
