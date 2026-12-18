import json
import re
from itertools import chain, repeat
from pathlib import Path

import pytest
import yaml

from scripts import release

SHA = "a" * 40
OTHER_SHA = "b" * 40
ROOT = Path(__file__).resolve().parents[1]


def test_release_drafter_separates_main_and_v2_drafts():
    workflow = yaml.load(
        (ROOT / ".github/workflows/release_drafter.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    main = yaml.safe_load((ROOT / ".github/release-drafter.yml").read_text())
    v2 = yaml.safe_load((ROOT / ".github/release-drafter-v2.yml").read_text())
    steps = workflow["jobs"]["update_release_draft"]["steps"]

    assert workflow["on"]["push"]["branches"] == ["main", "v2"]
    assert main["commitish"] == "main" and main["filter-by-commitish"] is True
    assert v2["_extends"] == "release-drafter.yml"
    assert v2["commitish"] == "v2" and v2["filter-by-commitish"] is True
    assert v2["filter-by-range"] == ">=2.0.0 <2.0.1"
    assert v2["prerelease"] is True
    assert re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", v2["prerelease-identifier"])
    stable = next(step for step in steps if step.get("name") == "Update stable draft")
    prerelease = next(
        step for step in steps if step.get("name") == "Update v2 prerelease draft"
    )
    assert "refs/heads/main" in stable["if"]
    assert "refs/heads/v2" in prerelease["if"]
    assert prerelease["with"]["config-name"] == (
        "release-drafter-v2.yml@${{ github.sha }}"
    )
    assert prerelease["with"]["version"] == "${{ steps.version.outputs.version }}"
    assert workflow["concurrency"]["group"] == "release-publication"


def test_release_drafter_runs_pinned_resolver_with_pushed_config():
    workflow = yaml.load(
        (ROOT / ".github/workflows/release_drafter.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    steps = workflow["jobs"]["update_release_draft"]["steps"]
    checkout = next(
        step for step in steps if step.get("name") == "Checkout v2 release tooling"
    )
    resolver = next(step for step in steps if step.get("id") == "version")

    assert checkout["with"]["ref"] == "33ada4b1fa5174682c8071eee307844dae95c9b1"
    assert checkout["with"]["persist-credentials"] == "false"
    assert "refs/heads/v2" in checkout["if"] and "refs/heads/v2" in resolver["if"]
    assert (
        "contents/.github/release-drafter-v2.yml?ref=${GITHUB_SHA}" in resolver["run"]
    )
    assert ' > "$RUNNER_TEMP/release-drafter-v2.yml"' in resolver["run"]
    assert '--config "$RUNNER_TEMP/release-drafter-v2.yml"' in resolver["run"]


def test_prepare_workflow_uses_draft_version_for_selected_branch():
    workflow = yaml.load(
        (ROOT / ".github/workflows/prepare_release.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    steps = workflow["jobs"]["prepare"]["steps"]
    resolver = next(step for step in steps if step.get("id") == "version")
    manifest = next(
        step for step in steps if step.get("name") == "Update manifest version"
    )
    create_pr = next(
        step
        for step in steps
        if step.get("name") == "Create release branch and pull request"
    )

    assert "version" not in inputs
    assert 'scripts/release.py draft-version "$BRANCH"' in resolver["run"]
    assert "REQUESTED_VERSION" not in resolver["env"]
    assert manifest["env"]["VERSION"] == "${{ steps.version.outputs.version }}"
    assert create_pr["env"]["VERSION"] == "${{ steps.version.outputs.version }}"
    assert workflow["concurrency"]["group"] == "release-publication"


@pytest.mark.parametrize(
    ("branch", "version"),
    [
        ("main", "1.5.1"),
        ("main", "2.0.0"),
        ("main", "2.1.3"),
        ("v2", "2.0.0-beta.1"),
        ("v2", "2.0.0-rc.2"),
    ],
)
def test_allowed_versions(branch, version):
    release.validate_version(branch, version)


@pytest.mark.parametrize(
    ("branch", "version"),
    [
        ("main", "2.0.0-beta.1"),
        ("main", "1.5.1-beta.1"),
        ("v2", "2.0.0"),
        ("v2", "2.1.0"),
        ("v2", "2.1.0-beta.1"),
        ("v2", "2.0.0-beta.01"),
        ("v2", "2.0.0-beta.1;echo"),
        ("other", "1.5.1"),
    ],
)
def test_disallowed_versions(branch, version):
    with pytest.raises(ValueError):
        release.validate_version(branch, version)


def test_manifest_must_match_requested_version(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": "2.0.0-beta.1"}))
    release.validate_manifest("2.0.0-beta.1", manifest)
    with pytest.raises(ValueError, match="Manifest version"):
        release.validate_manifest("2.0.0-beta.2", manifest)


def setup_remote(monkeypatch, *, branch="v2", tag_sha=None, releases=(), heads=None):
    calls = []
    heads = heads or [SHA]
    head_values = chain(heads, repeat(heads[-1]))
    tag = [tag_sha]

    def remote_ref(ref):
        return next(head_values) if ref == f"refs/heads/{branch}" else tag[0]

    def api(*args):
        calls.append(("api", args))
        if "--slurp" in args:
            return [list(releases)]
        if "POST" in args:
            tag[0] = SHA
            return {}
        if "PATCH" in args:
            return {}
        return next(item for item in releases if args[0].endswith(f"/{item['id']}"))

    def run(*args):
        calls.append(("run", args))
        return ""

    monkeypatch.setattr(release, "remote_ref", remote_ref)
    monkeypatch.setattr(release, "api", api)
    monkeypatch.setattr(release, "run", run)
    return calls


def draft(tag, *, prerelease, draft=True, release_id=42, target=None):
    return {
        "id": release_id,
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "target_commitish": target or ("v2" if prerelease else "main"),
    }


def test_v2_tags_existing_unpublished_prerelease_without_changing_notes(monkeypatch):
    calls = setup_remote(
        monkeypatch, releases=[draft("v2.0.0-beta.1", prerelease=True)]
    )
    release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert (
        "api",
        (
            "repos/owner/repo/git/refs",
            "--method",
            "POST",
            "-f",
            "ref=refs/tags/v2.0.0-beta.1",
            "-f",
            f"sha={SHA}",
        ),
    ) in calls
    assert not any(kind == "run" or "PATCH" in args for kind, args in calls)


def test_main_publishes_only_matching_stable_draft(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        branch="main",
        releases=[
            draft("v1.5.2", prerelease=False, release_id=43),
            draft("v1.5.1", prerelease=False),
        ],
    )
    release.publish("main", "1.5.1", SHA, "owner/repo")
    patch = next(args for kind, args in calls if kind == "api" and "PATCH" in args)
    assert patch[0] == "repos/owner/repo/releases/42"
    assert "draft=false" in patch
    assert "prerelease=false" in patch
    assert calls.index(("api", patch)) > 1


def test_main_publishes_stable_v2_draft(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        branch="main",
        releases=[draft("v2.0.0", prerelease=False)],
    )
    release.publish("main", "2.0.0", SHA, "owner/repo")
    patch = next(args for kind, args in calls if kind == "api" and "PATCH" in args)
    assert patch[0] == "repos/owner/repo/releases/42"
    assert "draft=false" in patch
    assert "prerelease=false" in patch


def test_v2_retry_keeps_existing_draft(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=True)],
    )
    release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 3
    assert all("POST" not in args and "PATCH" not in args for _, args in calls)


def test_existing_published_release_is_an_idempotent_noop(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=True, draft=False)],
    )
    release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_conflicting_tag_never_writes(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=OTHER_SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=True)],
    )
    with pytest.raises(ValueError, match="different commit"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_branch_advancing_during_validation_prevents_tag_creation(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        heads=[SHA, OTHER_SHA],
        releases=[draft("v2.0.0-beta.1", prerelease=True)],
    )
    with pytest.raises(ValueError, match="Branch head changed"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_wrong_release_type_never_writes(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=False)],
    )
    with pytest.raises(ValueError, match="prerelease flag"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_stable_release_requires_matching_draft(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        branch="main",
        releases=[draft("v1.5.2", prerelease=False)],
    )
    with pytest.raises(ValueError, match="No matching"):
        release.publish("main", "1.5.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_changed_stable_draft_is_not_published(monkeypatch):
    calls = setup_remote(
        monkeypatch, branch="main", releases=[draft("v1.5.1", prerelease=False)]
    )
    original_api = release.api

    def api(*args):
        if args == ("repos/owner/repo/releases/42",):
            return draft("v1.5.2", prerelease=False)
        return original_api(*args)

    monkeypatch.setattr(release, "api", api)
    with pytest.raises(ValueError, match="Draft .* changed"):
        release.publish("main", "1.5.1", SHA, "owner/repo")
    assert not any("PATCH" in args for _, args in calls)


def test_v2_missing_draft_is_rejected_without_writes(monkeypatch):
    calls = setup_remote(monkeypatch)
    with pytest.raises(ValueError, match="No matching Release Drafter draft"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("history", "identifier", "expected"),
    [
        ([], "alpha", "2.0.0-alpha.1"),
        (
            [draft("v2.0.0-alpha.1", prerelease=True, draft=False)],
            "alpha",
            "2.0.0-alpha.2",
        ),
        (
            [
                draft("v2.0.0-alpha.8", prerelease=True, draft=False),
                draft("v2.0.0-alpha.2", prerelease=True, draft=False),
                draft("v2.0.0-beta.1", prerelease=True, draft=False),
                draft("v2.0.0-alpha.9", prerelease=True),
                draft("v1.5.1", prerelease=False, draft=False),
            ],
            "alpha",
            "2.0.0-alpha.9",
        ),
        (
            [draft("v2.0.0-alpha.8", prerelease=True, draft=False)],
            "beta",
            "2.0.0-beta.1",
        ),
    ],
)
def test_next_prerelease_uses_published_v2_number_for_configured_identifier(
    monkeypatch, tmp_path, history, identifier, expected
):
    config = tmp_path / "drafter.yml"
    config.write_text(f"prerelease-identifier: '{identifier}'\n")
    setup_remote(monkeypatch, releases=history)
    assert release.next_prerelease("owner/repo", config) == expected


def test_next_prerelease_refuses_to_change_tagged_draft(monkeypatch, tmp_path):
    config = tmp_path / "drafter.yml"
    config.write_text("prerelease-identifier: 'alpha'\n")
    setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-alpha.2", prerelease=True)],
    )
    with pytest.raises(ValueError, match="Publish the tagged v2 draft"):
        release.next_prerelease("owner/repo", config)


def test_next_prerelease_rejects_existing_unreleased_tag(monkeypatch, tmp_path):
    config = tmp_path / "drafter.yml"
    config.write_text("prerelease-identifier: 'alpha'\n")
    setup_remote(monkeypatch, tag_sha=OTHER_SHA)
    with pytest.raises(ValueError, match="Tag v2.0.0-alpha.1 already exists"):
        release.next_prerelease("owner/repo", config)


@pytest.mark.parametrize(
    "config_text",
    ["", "prerelease-identifier: 'bad.value'\n", "prerelease-identifier: 123\n"],
)
def test_next_prerelease_rejects_invalid_identifier(monkeypatch, tmp_path, config_text):
    config = tmp_path / "drafter.yml"
    config.write_text(config_text)
    with pytest.raises(ValueError, match="exactly one valid"):
        release.next_prerelease("owner/repo", config)


def test_prepare_uses_matching_v2_draft_version(monkeypatch):
    setup_remote(
        monkeypatch,
        releases=[
            draft("v1.5.2", prerelease=False, release_id=43),
            draft("v2.0.0-alpha.2", prerelease=True),
        ],
    )
    assert release.draft_version("owner/repo", "v2") == "2.0.0-alpha.2"


def test_prepare_uses_main_draft_version_among_other_releases(monkeypatch):
    setup_remote(
        monkeypatch,
        releases=[
            draft("v2.0.0-alpha.2", prerelease=True, release_id=43),
            draft("v1.5.1", prerelease=False, draft=False, release_id=44),
            draft("v1.5.2", prerelease=False, target="refs/heads/main"),
        ],
    )
    assert release.draft_version("owner/repo", "main") == "1.5.2"


def test_prepare_uses_stable_v2_main_draft(monkeypatch):
    setup_remote(
        monkeypatch,
        branch="main",
        releases=[draft("v2.0.0", prerelease=False)],
    )
    assert release.draft_version("owner/repo", "main") == "2.0.0"


@pytest.mark.parametrize(
    ("releases", "error"),
    [
        ([], "No matching main"),
        ([draft("v2.0.0-alpha.1", prerelease=True)], "No matching main"),
        ([draft("v1.5.1", prerelease=False, target="v2")], "different branch"),
        ([draft("v1.5.1", prerelease=True, target="main")], "prerelease flag"),
        ([draft("1.5.1", prerelease=False)], "invalid tag"),
        ([draft("v1.5.01", prerelease=False)], "not allowed"),
        ([draft("v2.0.0", prerelease=False, target="v2")], "No matching main"),
        ([draft("v1.5.1-beta.1", prerelease=False)], "not allowed"),
        (
            [
                draft("v1.5.1", prerelease=False),
                draft("v1.5.2", prerelease=False, release_id=43),
            ],
            "Multiple main",
        ),
    ],
)
def test_prepare_rejects_missing_ambiguous_or_invalid_main_draft(
    monkeypatch, releases, error
):
    setup_remote(monkeypatch, branch="main", releases=releases)
    with pytest.raises(ValueError, match=error):
        release.draft_version("owner/repo", "main")


def test_prepare_rejects_tagged_main_draft(monkeypatch):
    setup_remote(
        monkeypatch,
        branch="main",
        tag_sha=SHA,
        releases=[draft("v1.5.1", prerelease=False)],
    )
    with pytest.raises(ValueError, match="already has a tag"):
        release.draft_version("owner/repo", "main")


@pytest.mark.parametrize(
    ("changed", "error"),
    [
        (draft("v1.5.2", prerelease=False), "changed while preparing"),
        (draft("v1.5.1", prerelease=False, target="v2"), "different branch"),
        (draft("v1.5.1", prerelease=True, target="main"), "prerelease flag"),
        (draft("v1.5.1", prerelease=False, draft=False), "changed while preparing"),
    ],
)
def test_prepare_refuses_main_draft_changed_after_listing(monkeypatch, changed, error):
    setup_remote(
        monkeypatch, branch="main", releases=[draft("v1.5.1", prerelease=False)]
    )
    original_api = release.api

    def api(*args):
        if args == ("repos/owner/repo/releases/42",):
            return changed
        return original_api(*args)

    monkeypatch.setattr(release, "api", api)
    with pytest.raises(ValueError, match=error):
        release.draft_version("owner/repo", "main")


@pytest.mark.parametrize(
    ("branch", "tag", "prerelease", "version"),
    [
        ("main", "v1.5.1", False, "1.5.1"),
        ("v2", "v2.0.0-alpha.1", True, "2.0.0-alpha.1"),
    ],
)
def test_draft_version_cli_resolves_selected_branch(
    monkeypatch, capsys, branch, tag, prerelease, version
):
    setup_remote(
        monkeypatch,
        branch=branch,
        releases=[draft(tag, prerelease=prerelease)],
    )
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(release.sys, "argv", ["release.py", "draft-version", branch])
    assert release.main() == 0
    assert capsys.readouterr().out.strip() == version


@pytest.mark.parametrize(
    "releases",
    [
        [],
        [draft("v2.0.0-alpha.1", prerelease=True, target="main")],
        [draft("v2.0.0-alpha.1", prerelease=False, target="v2")],
        [
            draft("v2.0.0-alpha.1", prerelease=True),
            draft("v2.0.0-beta.1", prerelease=True),
        ],
        [draft("v2.1.0-alpha.1", prerelease=True)],
        [draft("v2.0.0-alpha", prerelease=True)],
    ],
)
def test_prepare_rejects_missing_ambiguous_or_invalid_v2_draft(monkeypatch, releases):
    setup_remote(monkeypatch, releases=releases)
    with pytest.raises(ValueError):
        release.draft_version("owner/repo", "v2")


def test_prepare_rejects_tagged_v2_draft(monkeypatch):
    setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-alpha.1", prerelease=True)],
    )
    with pytest.raises(ValueError, match="already has a tag"):
        release.draft_version("owner/repo", "v2")


def test_v2_changed_draft_is_not_tagged(monkeypatch):
    calls = setup_remote(
        monkeypatch, releases=[draft("v2.0.0-beta.1", prerelease=True)]
    )
    original_api = release.api

    def api(*args):
        if args == ("repos/owner/repo/releases/42",):
            return draft("v2.0.0-beta.2", prerelease=True)
        return original_api(*args)

    monkeypatch.setattr(release, "api", api)
    with pytest.raises(ValueError, match="Draft .* changed"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert not any("POST" in args or "PATCH" in args for _, args in calls)


def test_prepare_refuses_draft_changed_after_listing(monkeypatch):
    setup_remote(monkeypatch, releases=[draft("v2.0.0-alpha.1", prerelease=True)])
    original_api = release.api

    def api(*args):
        if args == ("repos/owner/repo/releases/42",):
            return draft("v2.0.0-alpha.2", prerelease=True)
        return original_api(*args)

    monkeypatch.setattr(release, "api", api)
    with pytest.raises(ValueError, match="changed while preparing"):
        release.draft_version("owner/repo", "v2")


def test_published_v2_release_without_tag_is_rejected(monkeypatch):
    calls = setup_remote(
        monkeypatch, releases=[draft("v2.0.0-beta.1", prerelease=True, draft=False)]
    )
    with pytest.raises(ValueError, match="without the validated tag"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert all("POST" not in args and "PATCH" not in args for _, args in calls)
