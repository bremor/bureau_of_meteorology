# Repository guidance

## Development and checks

- Use Conventional Commits for commit messages, such as `feat: add forecasts`,
  `fix: handle missing data`, or `chore: update release tooling`.
- The locked development environment uses Python 3.11 and Home Assistant
  2023.9.0; `uv sync --locked --group dev` installs it. `./scripts/setup`
  bootstraps `uv` if needed and syncs dependencies.
- Run all tests with `./scripts/test`, or a single test with
  `uv run --locked pytest -q tests/test_setup_entry.py::test_setup_entry_raises_not_ready_when_bom_unreachable`.
  Tests use pytest, pytest-asyncio, and mocked Home Assistant objects and HTTP
  responses; they do not require a live BoM service.
- `./scripts/lint` runs Ruff formatting and lint fixes across the repository and
  **modifies files**. Do not run it during routine changes because it can
  reformat unrelated files. Run `uv run --locked ruff format --check <paths>`
  and `uv run --locked ruff check <paths>` on changed files instead. Ensure
  changed files pass, fixing newly introduced failures and reporting any
  pre-existing failures. The whole-tree Ruff baseline is not clean; do not fix
  unrelated pre-existing failures. Release CI checks `scripts/release.py` and
  `tests/test_release.py`.
- `./scripts/develop` starts Home Assistant with the local `config` directory
  and custom component. CI also runs HACS and Hassfest validation, plus an
  experimental newer Home Assistant/Python compatibility test.

## Architecture

- This is a HACS/Home Assistant custom integration for Australian locations.
  The config flow validates coordinates against BoM, then collects entity names
  and sensor choices. Options flow defaults to saved options before original
  entry data; option changes reload the entry. Config entry version 1 migrates
  to version 2 in `__init__.py`.
- `async_setup_entry` creates a per-entry `Collector` and
  `BomDataUpdateCoordinator`, stores them in `hass.data[DOMAIN][entry_id]`, and
  forwards setup to the sensor and weather platforms. Missing initial location
  data raises `ConfigEntryNotReady`. Entities subscribe to the coordinator
  rather than polling individually.
- The active `PyBoM/collector.py` fetches location, observation, hourly, daily,
  and warning data using six- and seven-character geohashes. It retries and
  caches endpoint payloads, then flattens/formats fields consumed by entities.
  Both the coordinator and collector enforce five-minute update behavior.
  `PyBoM/api_client.py` contains a separate, currently dormant newer API client
  and payload adapters; changing it does not change the active collector.
- `const.py` defines sensor descriptions and configuration keys used by the
  config flow and entity setup. `sensor.py` creates selected observation,
  forecast and warning sensors; `weather.py` exposes daily and hourly weather
  entities. `conditions.py` resolves current conditions from fresh daily data,
  then fresh hourly data, otherwise marks the condition unavailable.

## Integration conventions

- Preserve entity and device identifiers when changing names, configuration or
  sensor descriptions: unload/reload reconciles the entity registry using
  configured names and monitored fields. Check both setup and cleanup paths.
- Cached payloads do not imply a successful refresh. The collector tracks
  `last_update_success` separately, preserves it on throttled calls, and
  weather availability depends on both collector and coordinator status.
  Condition fallback also checks payload timestamps and location timezone.
- When changing config-flow fields or user-facing text, check `strings.json`
  and `translations/en.json` alongside both initial and options flows.
- Release work is branch-aware: `main` is the stable v1 line and `v2` is the
  prerelease line. Target new features at `v2`; stable bug fixes go to `main`
  and should be forward-ported to `v2` through a reviewed synchronization PR
  unless the affected code no longer exists there. The manifest version must
  match the release tag; v2 GitHub prerelease drafts are published manually.
  Follow `DEVELOPMENT.md` for the dispatch, validation, recovery and eventual
  promotion procedure.
