# Development

## Agent skills and instructions

To aid with agent development, instructions and skills are provided in the repository.

Skills are maintained using [apm](https://microsoft.github.io/apm/). Custom skills are added/edited in `.apm/skills`. You use `apm install` to propagate changes to `.agents` and `.claude`

`apm` can also be used to add and update other external plugins as required.

## Branches

- `main` receives v1 fixes and produces stable `1.x` releases.
- `v2` receives v2 development and produces `2.0.0` prereleases.

Create feature branches from the relevant upstream branch, push them to your
fork, and open a PR to that upstream branch. Regularly bring v1 fixes into `v2`
through a reviewed synchronization PR. Do not merge `v2` into `main` until v2
is ready to replace v1.

## Preparing a release

1. Merge the changes into the appropriate upstream branch.
2. Run the local checks:

   ```bash
   ./scripts/test
   ./scripts/lint
   ```

3. In the upstream repository's **Actions** tab, run **Prepare Release** from
   `main` and select the release branch (`main` for v1 or `v2` for v2). The
   workflow uses that branch's current Release Drafter draft version.
4. Review and merge the generated `release/v<version>` PR into the selected
   branch. The manifest version must match the intended tag exactly.

GitHub may suppress or require approval for workflows triggered by the
`GITHUB_TOKEN` that creates the release PR. Check the PR's status before
merging; do not assume the presence of the PR means CI ran.

## Validating and releasing

Run **Publish Release** from `main` in the upstream repository's Actions tab.
Select the actual release branch and the same version as the merged manifest.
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

- **v1:** Release Drafter continues to maintain the draft on `main`. The
  workflow requires a matching stable draft and publishes it after validation.
  An unrelated draft is not changed.
- **v2:** Release Drafter maintains a separate pre-release draft on `v2`.
  The workflow requires that matching draft, creates its tag after validation,
  and does not publish it. Review the notes and verify that the tag still points
  to the SHA shown in the successful workflow run, then publish the draft
  manually on GitHub. Do not publish if the tag was moved. Users can opt into
  prereleases with the HACS pre-release switch.

The v2 draft is numbered `v2.0.0-alpha.N`, starting at 1 and incrementing from
published releases with the same identifier. To switch to another stage, such
as `beta` or `rc`, change `prerelease-identifier` in
`.github/release-drafter-v2.yml` on `v2`; the new stage starts at 1. A v2 draft
with a validated tag must be published before Release Drafter can update it
for another release. Before preparing or publishing, ensure the trusted
Prepare Release and Publish Release workflows and `scripts/release.py` on
`main` include the v2 draft changes; dispatching those workflows from `main`
uses the `main` copy of the tooling.

Release Drafter runs its v2 version resolver from a pinned, reviewed commit,
but reads the v2 configuration at the triggering commit. When updating the
resolver, review the new revision and update the checkout pin in
`.github/workflows/release_drafter.yml`; ensure that revision remains available
in the repository.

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
an unrelated draft or move a release tag to force a retry. If either branch
has no matching draft, correct Release Drafter before rerunning.

## Promoting v2

1. Merge remaining `main` fixes into `v2`, verify the upgrade from v1, and
   document configuration migration, backups and rollback restrictions.
2. Update and test `scripts/release.py` so `main` accepts stable `2.x` versions
   while `v2` remains prerelease-only. Include this change in the promotion PR:
   release workflows are dispatched from `main` and use its trusted tooling.
3. Open and merge a reviewed PR from `v2` to `main`.
4. Prepare and validate the stable `2.0.0` release from the final `main` commit.
   The manifest version must be updated through the generated release PR.
5. Retire the temporary `v2` branch. Keep the final v1 tag; create a `1.x`
   maintenance branch only if v1 support remains necessary.
