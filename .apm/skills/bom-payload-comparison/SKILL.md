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
   capture. If a capture is missing or incomplete, report that limitation. For
   client-rendered pages, inspect the captured JavaScript that transforms the
   relevant API field and passes it to the displayed component; follow the
   actual rounding helper rather than inferring behavior from its name.
2. Trace the relevant data through
   `custom_components/bureau_of_meteorology/PyBoM/api_client.py`
   (`NewApiPayloadMapper`), `new_collector.py`, and the consuming `sensor.py`
   or `weather.py`. For warnings also inspect `PyBoM/warning_mapper.py`.
   Compare the same location, units, timestamps, timezone, and forecast period;
   distinguish raw API data from BoM's displayed values. Record the page view
   and requested station ID: Today and Past may use different stations, and a
   station page's nearest alternative may not be the place's selected station.
3. Check missing or stale data and conversions. Forecast temperatures use
   `_round_forecast_temperature`; the mapper rounds feels-like observations to
   one decimal, while other observation temperatures retain their precision.
   For rounding changes check positive and negative values and tie cases against
   evidence, not an assumed language-default rounding rule. Preserve cache,
   refresh-success, and availability semantics when relevant.
4. Report the source field, mapping, actual and expected output, and any
   uncertainty. Distinguish values observed in a screenshot or rendered page
   from values calculated using captured JavaScript, and do not assume matching
   timestamps or stations. If a fix is requested, add focused mocked cases to
   the existing `tests/test_api_client.py`, `tests/test_new_collector.py`, or
   entity tests as appropriate. Run the affected tests with
   `uv run --locked python -m pytest -q <test paths>` and changed-file Ruff checks per
   `AGENTS.md`. Never include sensitive capture contents in fixtures or output.
