# Contributing

Contributions to the Bureau of Meteorology Home Assistant integration are welcome. The aim of these guidelines is to keep changes consistent, maintainable and straightforward to review and release.

## Before starting

- Check existing issues and pull requests to avoid duplicating work.
- Discuss significant features, breaking changes or architectural changes with the maintainers before implementation.
- Keep pull requests focused on a single change. Where practical, deliver larger features incrementally so that each merged change can be released independently.

## Development environment

Fork the repository and create a branch from the current upstream `main` branch. Follow [DEVELOPMENT.md](DEVELOPMENT.md) for any additional development instructions.

Where the repository provides `pyproject.toml` and `uv.lock`, use `uv` to install the development dependencies from the repository root:

```bash
uv sync --locked --group dev
```

Use the Python and Home Assistant versions defined by the project's dependency configuration and CI workflows. Do not change dependency versions or regenerate the lockfile unless required by the proposed change.

## Code quality and linting

Follow existing coding conventions and relevant [Home Assistant developer guidance](https://developers.home-assistant.io/). Prefer simple solutions, reuse existing functionality where appropriate, and avoid unrelated refactoring.

Use Ruff to check linting and formatting without modifying files:

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
```

Where available, `./scripts/lint` can apply formatting and automatic lint fixes. Review the resulting diff before committing. If the repository has existing violations, avoid introducing new ones or including unrelated formatting changes in a feature PR. Report any existing failures that prevent the full checks from passing.

## Testing

Run the existing test suite before and after making changes, where practical:

```bash
uv run --locked pytest -v
```

To run the suite with coverage:

```bash
uv run --locked pytest -v --cov=custom_components/bureau_of_meteorology --cov-report=term-missing
```

- Add or update tests for new behaviour and bug fixes where applicable.
- Include relevant error handling, edge cases and regression scenarios.
- Use mocks or synthetic fixtures rather than relying on live BOM requests in automated tests.
- Review coverage of changed functionality; a coverage percentage alone does not demonstrate adequate testing.
- Do not treat skipped tests or no tests collected as evidence of successful validation.

For integration changes that affect configuration, entities, updates or lifecycle behaviour, test on a Home Assistant instance where practical. Record the Home Assistant version, scenario and results in the pull request. Disclose any applicable runtime testing that could not be completed.

## Test coverage

The Test workflow generates a coverage report for the integration. The Coverage Comment workflow publishes a summary on the pull request after a successful test run. Review the published report as well as the local coverage output.

To reproduce the coverage output used by CI:

```bash
uv run --locked pytest -v --cov=custom_components/bureau_of_meteorology --cov-report=term-missing --cov-report=xml:coverage.xml
```

- Review overall coverage and coverage of new or modified code. Add meaningful tests for uncovered behaviour, including failure paths.
- Avoid reducing existing coverage without a documented justification agreed with the maintainer.
- Meet any coverage thresholds enforced by the repository. Do not exclude code or weaken tests simply to improve the reported percentage.

## Continuous integration

Review the checks configured under `.github/workflows/` and the results in the pull request's Checks tab. These workflows are the source of truth for automated checks currently in place.

Review all applicable checks, including:

| Check | Contributor expectation |
| --- | --- |
| Test | Automated tests pass in the required environments. |
| Coverage Comment | Review the PR coverage report and address relevant gaps or regressions. |
| CodeQL Advanced | Review Python and GitHub Actions security findings and resolve issues introduced by the change. |
| Ruff | Run linting and formatting locally and satisfy any configured CI checks. |
| HACS | Pass repository validation once introduced, subject to agreed baseline exceptions. |
| Hassfest | Pass Home Assistant integration validation once introduced, subject to agreed baseline exceptions. |

Repository branch protection and rulesets may apply additional requirements not defined in the workflow files. Follow the current merge requirements shown on the pull request.

Resolve failures caused by the proposed changes. Where a check already fails on the target branch, document the existing failure and agree its treatment with the maintainer. Do not disable checks, suppress findings or weaken tests simply to obtain a passing result.

## AI-assisted contributions

AI-assisted development is welcome. Contributors remain responsible for the submitted changes and should be able to explain them. Review AI-generated code for correctness, unnecessary complexity, maintainability, security and regression risk. Verify generated tests and do not rely on AI-reported test results without running the checks.

## GitHub Copilot review

Where GitHub Copilot code review is enabled, review its feedback as part of the pull request process, whether or not AI was used to develop the change.

- Assess each actionable finding and address valid concerns about correctness, security, test coverage, unnecessary complexity or maintainability.
- Explain why a suggestion is not applicable or why an alternative solution is preferable. Resolve conversations where appropriate rather than accepting suggestions blindly.
- Run the relevant checks again after making changes and request a further review where appropriate and available.

Copilot feedback supplements human review. It does not replace automated tests or maintainer approval. Follow any applicable repository review and conversation-resolution requirements.

## Submitting a pull request

Include a concise description of the change, why it is needed, relevant linked issues, test results and any known limitations. Update documentation where behaviour or configuration changes. Avoid including credentials, personal data, restricted BOM payloads or generated local files.

Before submitting, confirm the following where applicable:

- [ ] The change is focused and can be reviewed independently.
- [ ] Existing behaviour and compatibility have been considered.
- [ ] Ruff lint and formatting checks have been run.
- [ ] Relevant automated tests have been added or updated.
- [ ] The full test suite, local coverage and published PR coverage report have been reviewed; any coverage regression is explained.
- [ ] Applicable coverage thresholds have been met.
- [ ] Relevant Home Assistant runtime testing has been completed or limitations documented.
- [ ] Applicable CI checks have been reviewed; failures are explained.
- [ ] GitHub Copilot and human review feedback have been addressed or explained where applicable.
- [ ] Required checks, approvals and conversation-resolution requirements are satisfied before merge.
- [ ] The final diff has been reviewed for correctness, simplicity and unrelated changes.

For release procedures, refer to [DEVELOPMENT.md](DEVELOPMENT.md). Maintainers retain responsibility for release preparation and publication.
