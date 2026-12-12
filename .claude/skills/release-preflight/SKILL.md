---
name: release-preflight
description: Perform a read-only preflight for a Bureau of Meteorology release, including branch, draft, manifest, tag, and validation status. Use before preparing, validating, or publishing a release.
---

# Release preflight

Read `DEVELOPMENT.md`, the relevant release workflows, and
`scripts/release.py` first; their current behavior governs this checklist.
If any of these files or required GitHub API data cannot be read, stop and
report **not verified**, listing exactly which sources were unavailable; do not
infer their contents.
Identify the upstream repository, release branch, version, and intended stage
(prepare, validate/publish, or manual v2 draft publication). If these cannot be
determined reliably, ask before proceeding. Inspect GitHub state read-only and
distinguish the upstream branch head from the local checkout.

1. Verify branch and version policy: `main` is stable v1; `v2` is a v2
   prerelease. Check the trusted workflow and script versions on `main`,
   because dispatches run from `main`. Identify the matching Release Drafter
   draft, its target, tag name, prerelease flag, and any ambiguous drafts.
2. Compare the release branch head, manifest version, draft tag, existing tag
   target, and intended version. A tagless draft is expected before validation;
   the manifest must match the intended version after the release PR is merged.
   Do not assume a draft's target branch overrides an existing tag.
3. Check the release PR and actual workflow runs, including whether CI was
   suppressed or awaits approval. For publication, verify blocking test, HACS,
   Hassfest, and release-tool lint checks passed for the exact release SHA.
   The newer Home Assistant test is experimental, and Validate Release is
   defense in depth. A failing or missing run of either does not block
   publication; report it as a warning without changing a ready verdict.
4. For manual v2 publication, confirm the successful Publish Release run
   created the tag, then recheck that the tag still points to its validated SHA
   and that the matching draft remains a prerelease. For recovery, follow
   `DEVELOPMENT.md`; flag a conflicting tag or draft rather than changing it.

Report **ready**, **blocked**, or **not verified**, with the branch, version,
SHA, evidence, and remaining steps. Use **ready** only when every applicable
blocking check in steps 1–4 has passed for the exact release SHA; use
**blocked** when a blocking check fails or a conflicting tag or draft exists.
Use **not verified** when a required check cannot be inspected.
Preflight itself must not dispatch
workflows, merge PRs, publish releases, or create, move, or delete tags.
If the user later asks for such an action, it is a separate task requiring
explicit approval; never overwrite an unrelated draft or move a tag to force
a retry.
