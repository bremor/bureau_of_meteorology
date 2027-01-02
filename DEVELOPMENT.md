# Development

## Agent skills and instructions

To aid with agent development, instructions and skills are provided in the repository.

Skills are maintained using [apm](https://microsoft.github.io/apm/). Custom skills are added/edited in `.apm/skills`. You use `apm install` to propagate changes to `.agents` and `.claude`

`apm` can also be used to add and update other external plugins as required.

## Branches

`main` receives new features and bug fixes and produces stable `2.x` releases.

Create feature branches from `main`, push them to your fork, and open a PR
targeting `main`.

## Reproducible local development

The primary environment uses Python 3.11 and Home Assistant 2023.9.0.
Run these commands from the repository root on a clean checkout:

```bash
uv python install 3.11
./scripts/setup
./scripts/test
```

In the primary environment, setup uses
`uv sync --locked --python 3.11 --group dev` and tests use
`uv run --locked python -m pytest -q`. For a direct pytest invocation (including
failure when no tests are collected), use the latter command. Routine setup,
testing and linting must not regenerate the lockfile. To verify a clean install
and complete test run, use a fresh checkout without an existing `.venv`:

```bash
./scripts/setup
uv run --locked python -m pytest -q
git diff --exit-code HEAD -- uv.lock
```

The newer-HA compatibility job intentionally uses a separate `.venv-modern`
environment (Python 3.14 / HA 2026.11.0 at present) and installs with `uv pip`
using the constraints in `.github/workflows/test.yml`. Its Python and dependency
constraints are separate from the primary project lockfile; do not change
`pyproject.toml` or `uv.lock` to resolve that experimental environment.

### Dev containers

In VS Code, use **Dev Containers: Reopen in Container** and select either
**Bureau of Meteorology (HA 2023.9)** or **Bureau of Meteorology (HA 2026.12)**.
The first uses the locked development environment and `./scripts/develop`.

The second installs Home Assistant 2026.12.4 with Python 3.14 in
`~/.venv-bom-2026` inside the container. `./scripts/setup`,
`./scripts/develop`, and `./scripts/test` automatically use the modern
environment in that container.
Start Home Assistant with:

```bash
./scripts/develop
```

Rebuild an existing modern container to enable this detection. Until then, run
`bash .devcontainer/modern/develop.sh` or `bash .devcontainer/modern/setup.sh`
directly.

It uses the separate, gitignored `.config-ha-2026` directory, initialized with
a copy of the minimal `config/configuration.yaml`. Existing data is not copied
from or written to `config/`. Open the forwarded port 8123 to set up Home
Assistant and add the integration. Run tests with `./scripts/test`, or invoke
pytest directly:

```bash
~/.venv-bom-2026/bin/python -m pytest -q
```

`uv run --locked` still uses the original Python 3.11 environment. The modern
container's dependencies are resolved separately from `uv.lock`, like the
experimental CI job.

### Intentional dependency updates

Change `pyproject.toml` when dependency requirements need to change, then run
`uv lock --python 3.11`. To upgrade an existing locked dependency intentionally,
use `uv lock --python 3.11 --upgrade-package <package>`; use `--upgrade` only
when a deliberate full dependency refresh is required. Review the resulting
`uv.lock` diff, run the locked setup and full tests, and commit the dependency
changes and lockfile together. Do not use an unlocked sync to bypass an
out-of-date lockfile during routine development.

### Lint and type checking

Use non-mutating checks with the locked tool versions:

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pyright --pythonpath .venv/bin/python custom_components/bureau_of_meteorology
```

For routine PRs, scope Ruff checks to changed files as described in `AGENTS.md`.
`./scripts/lint` applies formatting and automatic lint fixes to the whole tree;
use it only when those edits are intended. Recheck the baseline on current
`main` before addressing outstanding Ruff or Pyright findings, and fix them in
the relevant modules rather than adding blanket suppressions. These checks
are not a claim that the current whole-tree baseline is clean.

### Config entry migration

The current config entry version is 3 (distinct from the integration release
version). `async_migrate_entry` in `custom_components/bureau_of_meteorology/__init__.py`
performs both steps for a v1 entry:

- v1 → v2: copy `forecasts_basename` to `weather_name` when present, preserving
  the remaining entry data and existing options.
- v2 → v3: advance the schema version without rewriting the saved settings.

The migration helper supports both older Home Assistant (direct entry version
assignment) and newer Home Assistant (`async_update_entry` with `version`).
Entries without a saved BoM place ID are resolved separately during setup from
saved coordinates and an unambiguous place match; ambiguous matches require
user selection. Existing entity identifiers and user settings must be retained.
Regression coverage is in `tests/test_setup_entry.py`.

## Preparing a release

1. Merge the changes into `main`.
2. Run the local checks:

   ```bash
   ./scripts/test
   ./scripts/lint
   ```

3. In the upstream repository's **Actions** tab, run **Prepare Release** from
   `main` and select `main` as the release branch. The workflow uses its current
   Release Drafter draft version.
4. Review and merge the generated `release/v<version>` PR into `main`. The
   manifest version must match the intended tag exactly.

GitHub may suppress or require approval for workflows triggered by the
`GITHUB_TOKEN` that creates the release PR. Check the PR's status before
merging; do not assume the presence of the PR means CI ran.

## Validating and releasing

Run **Publish Release** from `main` in the upstream repository's Actions tab.
Select `main` as the release branch and the same version as the merged manifest.
The workflow resolves the branch head and runs the blocking test, HACS,
Hassfest and release-tool lint checks against that commit. The newer Home
Assistant test remains experimental. Ruff checks only `scripts/release.py`
and `tests/test_release.py`: the existing repository does not yet pass
whole-tree Ruff checks. The workflow refuses to proceed if the version,
manifest, branch head, tag or release state conflicts.

For release validation, HACS runs from an image pinned by digest. Its
source-supported `REPOSITORY_REF` setting selects the resolved SHA, and the
workflow fails if validation falls back or does not confirm that SHA. Review
the validator's ref handling and log checks together when updating the image.

Release Drafter maintains the stable draft on `main`. The workflow requires a
matching stable draft and publishes it after validation. An unrelated draft is
not changed.

The tag is created only after the checks pass. The separate **Validate Release**
workflow is defense in depth, not the publication gate: events generated with
`GITHUB_TOKEN` may not trigger other workflows. Users with release permissions
can bypass this process manually; avoid creating or moving release tags outside
the workflow.

If publication fails after creating the tag, fix the problem and rerun the
same dispatch. A tag at the validated commit and a matching draft are safe to
retry; a tag at another commit, an ambiguous or wrongly targeted draft, or a
draft with the wrong prerelease flag is rejected. A tagless draft is expected
before validation. Investigate conflicts before making changes. Never overwrite
an unrelated draft or move a release tag to force a retry. If `main` has no
matching draft, correct Release Drafter before rerunning.
