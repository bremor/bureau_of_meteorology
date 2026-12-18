"""Validate release versions and safely publish or prepare a release."""

import argparse
import json
import os
import re
import subprocess
import sys

NUMBER = r"(?:0|[1-9][0-9]*)"
IDENTIFIER = r"(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)"
STABLE = re.compile(rf"(?:1|2)\.{NUMBER}\.{NUMBER}")
PRERELEASE = re.compile(rf"2\.0\.0-{IDENTIFIER}(?:\.{IDENTIFIER})*")
NUMBERED_PRERELEASE = re.compile(rf"v2\.0\.0-([A-Za-z][A-Za-z0-9-]*)\.({NUMBER})")
IDENTIFIER_SETTING = re.compile(
    r"""^prerelease-identifier:\s*['"]?([A-Za-z][A-Za-z0-9-]*)['"]?\s*$""",
    re.MULTILINE,
)


def validate_version(branch, version):
    if branch == "main" and STABLE.fullmatch(version):
        return
    if branch == "v2" and PRERELEASE.fullmatch(version):
        return
    raise ValueError(f"Version {version!r} is not allowed on {branch!r}")


def validate_manifest(version, path):
    with open(path, encoding="utf-8") as manifest:
        actual = json.load(manifest)["version"]
    if actual != version:
        raise ValueError(f"Manifest version {actual!r} does not match {version!r}")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def api(*args):
    return json.loads(run("gh", "api", *args))


def remote_ref(ref):
    lines = run("git", "ls-remote", "origin", ref, f"{ref}^{{}}").splitlines()
    refs = dict(line.split("\t", 1)[::-1] for line in lines)
    return refs.get(f"{ref}^{{}}", refs.get(ref))


def list_releases(repository):
    pages = api(f"repos/{repository}/releases?per_page=100", "--paginate", "--slurp")
    return [release for page in pages for release in page]


def v2_draft(releases):
    candidates = [
        item
        for item in releases
        if item["draft"]
        and (
            item.get("target_commitish") in ("v2", "refs/heads/v2")
            or item["tag_name"].startswith("v2.0.0-")
        )
    ]
    if len(candidates) > 1:
        raise ValueError("Multiple v2 release drafts exist")
    if not candidates:
        return None
    draft = candidates[0]
    if draft.get("target_commitish") not in ("v2", "refs/heads/v2"):
        raise ValueError("The v2 draft targets a different branch")
    if not draft["prerelease"]:
        raise ValueError("The v2 draft has the wrong prerelease flag")
    if not NUMBERED_PRERELEASE.fullmatch(draft["tag_name"]):
        raise ValueError("The v2 draft has an invalid tag")
    validate_version("v2", draft["tag_name"][1:])
    return draft


def main_draft(releases):
    candidates = [
        item
        for item in releases
        if item["draft"]
        and (
            item.get("target_commitish") in ("main", "refs/heads/main")
            or re.match(r"^v1(?:\.|$)", item["tag_name"])
        )
    ]
    if len(candidates) > 1:
        raise ValueError("Multiple main release drafts exist")
    if not candidates:
        return None
    draft = candidates[0]
    if draft.get("target_commitish") not in ("main", "refs/heads/main"):
        raise ValueError("The main draft targets a different branch")
    if draft["prerelease"]:
        raise ValueError("The main draft has the wrong prerelease flag")
    if not draft["tag_name"].startswith("v"):
        raise ValueError("The main draft has an invalid tag")
    validate_version("main", draft["tag_name"][1:])
    return draft


def draft_version(repository, branch):
    select_draft = main_draft if branch == "main" else v2_draft
    draft = select_draft(list_releases(repository))
    if draft is None:
        raise ValueError(f"No matching {branch} Release Drafter draft exists")
    current = api(f"repos/{repository}/releases/{draft['id']}")
    if select_draft([current]) is None or current["tag_name"] != draft["tag_name"]:
        raise ValueError(f"The {branch} draft changed while preparing the release")
    if remote_ref(f"refs/tags/{current['tag_name']}"):
        raise ValueError(f"The {branch} draft already has a tag")
    return current["tag_name"][1:]


def next_prerelease(repository, config_path):
    with open(config_path, encoding="utf-8") as config:
        identifiers = IDENTIFIER_SETTING.findall(config.read())
    if len(identifiers) != 1:
        raise ValueError("Configure exactly one valid prerelease-identifier")
    identifier = identifiers[0]
    releases = list_releases(repository)
    draft = v2_draft(releases)
    if draft and remote_ref(f"refs/tags/{draft['tag_name']}"):
        raise ValueError("Publish the tagged v2 draft before updating it")
    versions = [
        match
        for item in releases
        if not item["draft"] and item["prerelease"]
        if (match := NUMBERED_PRERELEASE.fullmatch(item["tag_name"]))
    ]
    numbers = [int(match[2]) for match in versions if match[1] == identifier]
    version = f"2.0.0-{identifier}.{max(numbers, default=0) + 1}"
    if remote_ref(f"refs/tags/v{version}"):
        raise ValueError(f"Tag v{version} already exists")
    return version


def check_draft(repository, release, tag, branch):
    current = api(f"repos/{repository}/releases/{release['id']}")
    if (
        current["tag_name"] != tag
        or not current["draft"]
        or current["prerelease"] != (branch == "v2")
        or current.get("target_commitish")
        not in (
            ("v2", "refs/heads/v2") if branch == "v2" else ("main", "refs/heads/main")
        )
    ):
        raise ValueError(f"Draft {tag} changed before publication")


def publish(branch, version, sha, repository):
    validate_version(branch, version)
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid commit SHA")
    tag = f"v{version}"
    tag_ref = f"refs/tags/{tag}"
    if remote_ref(f"refs/heads/{branch}") != sha:
        raise ValueError("Branch head changed after validation")

    releases = list_releases(repository)
    matches = [release for release in releases if release["tag_name"] == tag]
    if len(matches) > 1:
        raise ValueError(f"Multiple releases exist for {tag}")
    release = matches[0] if matches else None
    existing_tag = remote_ref(tag_ref)
    if existing_tag and existing_tag != sha:
        raise ValueError(f"Tag {tag} points to a different commit")
    if release and not existing_tag and not release["draft"]:
        raise ValueError(f"Release {tag} exists without the validated tag")
    if release and release["prerelease"] != (branch == "v2"):
        raise ValueError(f"Release {tag} has the wrong prerelease flag")
    if release and not release["draft"]:
        print(f"Release {tag} already published at {sha}")
        return
    if not release:
        raise ValueError(f"No matching Release Drafter draft exists for {tag}")
    if branch == "v2" and v2_draft(releases) != release:
        raise ValueError(f"No matching v2 Release Drafter draft exists for {tag}")
    if remote_ref(f"refs/heads/{branch}") != sha:
        raise ValueError("Branch head changed after validation")
    check_draft(repository, release, tag, branch)
    if not existing_tag:
        api(
            f"repos/{repository}/git/refs",
            "--method",
            "POST",
            "-f",
            f"ref={tag_ref}",
            "-f",
            f"sha={sha}",
        )
    if remote_ref(f"refs/heads/{branch}") != sha or remote_ref(tag_ref) != sha:
        raise ValueError("Branch or tag changed before release publication")
    if branch == "v2":
        check_draft(repository, release, tag, branch)
        print(f"Draft prerelease {tag} is tagged at {sha}; publish it manually")
    else:
        check_draft(repository, release, tag, branch)
        api(
            f"repos/{repository}/releases/{release['id']}",
            "--method",
            "PATCH",
            "-F",
            "draft=false",
            "-F",
            "prerelease=false",
            "-f",
            "make_latest=true",
        )
        print(f"Published {tag} at {sha}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=("check", "publish", "draft-version", "next-prerelease")
    )
    parser.add_argument("branch", choices=("main", "v2"))
    parser.add_argument("version", nargs="?")
    parser.add_argument("--sha")
    parser.add_argument("--manifest")
    parser.add_argument("--config")
    args = parser.parse_args()
    try:
        if args.action == "check":
            if not args.version:
                raise ValueError("version is required")
            validate_version(args.branch, args.version)
            if args.manifest:
                validate_manifest(args.version, args.manifest)
        elif args.action == "publish":
            if not args.sha or not args.version:
                raise ValueError("version and --sha are required for publication")
            publish(
                args.branch, args.version, args.sha, os.environ["GITHUB_REPOSITORY"]
            )
        elif args.action == "draft-version":
            print(draft_version(os.environ["GITHUB_REPOSITORY"], args.branch))
        else:
            if args.branch != "v2":
                raise ValueError(f"{args.action} is only supported for v2")
            if not args.config:
                raise ValueError("--config is required")
            print(next_prerelease(os.environ["GITHUB_REPOSITORY"], args.config))
    except (ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Release failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
