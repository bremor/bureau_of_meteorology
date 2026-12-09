import json
from itertools import chain, repeat

import pytest

from scripts import release

SHA = "a" * 40
OTHER_SHA = "b" * 40


@pytest.mark.parametrize(
    ("branch", "version"),
    [
        ("main", "1.5.1"),
        ("v2", "2.0.0-beta.1"),
        ("v2", "2.0.0-rc.2"),
    ],
)
def test_allowed_versions(branch, version):
    release.validate_version(branch, version)


@pytest.mark.parametrize(
    ("branch", "version"),
    [
        ("main", "2.0.0"),
        ("main", "1.5.1-beta.1"),
        ("v2", "2.0.0"),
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


def draft(tag, *, prerelease, draft=True, release_id=42):
    return {"id": release_id, "tag_name": tag, "prerelease": prerelease, "draft": draft}


def test_v2_creates_tag_and_unpublished_prerelease(monkeypatch):
    calls = setup_remote(monkeypatch)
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
    command = next(args for kind, args in calls if kind == "run")
    assert command[:4] == ("gh", "release", "create", "v2.0.0-beta.1")
    assert "--draft" in command
    assert "--prerelease" in command
    assert "--verify-tag" in command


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


def test_v2_retry_keeps_existing_draft(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=True)],
    )
    release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1
    assert "--slurp" in calls[0][1]


def test_existing_published_release_is_an_idempotent_noop(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        tag_sha=SHA,
        releases=[draft("v2.0.0-beta.1", prerelease=True, draft=False)],
    )
    release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_conflicting_tag_never_writes(monkeypatch):
    calls = setup_remote(monkeypatch, tag_sha=OTHER_SHA)
    with pytest.raises(ValueError, match="different commit"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1


def test_branch_advancing_during_validation_prevents_tag_creation(monkeypatch):
    calls = setup_remote(monkeypatch, heads=[SHA, OTHER_SHA])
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


def test_prerelease_draft_without_validated_tag_is_rejected(monkeypatch):
    calls = setup_remote(
        monkeypatch,
        releases=[draft("v2.0.0-beta.1", prerelease=True)],
    )
    with pytest.raises(ValueError, match="without the validated tag"):
        release.publish("v2", "2.0.0-beta.1", SHA, "owner/repo")
    assert len(calls) == 1
