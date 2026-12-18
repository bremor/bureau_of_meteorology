# Development

## Agent skills and instructions

To aid with agent development, instructions and skills are provided in the repository.

Skills are maintained using [apm](https://microsoft.github.io/apm/). Custom skills are added/edited in `.apm/skills`. You use `apm install` to propagate changes to `.agents` and `.claude`

`apm` can also be used to add and update other external plugins as required.

## Branches

`main` receives new features and bug fixes and produces stable `2.x` releases.

Create feature branches from `main`, push them to your fork, and open a PR
targeting `main`.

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
