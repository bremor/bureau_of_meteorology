"""Validate release versions and safely publish or prepare a release."""

import argparse
import json
import os
import re
import subprocess
import sys

NUMBER = r"(?:0|[1-9][0-9]*)"
IDENTIFIER = r"(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)"
STABLE = re.compile(rf"1\.{NUMBER}\.{NUMBER}")
PRERELEASE = re.compile(rf"2\.0\.0-{IDENTIFIER}(?:\.{IDENTIFIER})*")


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


def publish(branch, version, sha, repository):
    validate_version(branch, version)
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid commit SHA")
    tag = f"v{version}"
    tag_ref = f"refs/tags/{tag}"
    if remote_ref(f"refs/heads/{branch}") != sha:
        raise ValueError("Branch head changed after validation")

    pages = api(f"repos/{repository}/releases?per_page=100", "--paginate", "--slurp")
    matches = [
        release for page in pages for release in page if release["tag_name"] == tag
    ]
    if len(matches) > 1:
        raise ValueError(f"Multiple releases exist for {tag}")
    release = matches[0] if matches else None
    existing_tag = remote_ref(tag_ref)
    if existing_tag and existing_tag != sha:
        raise ValueError(f"Tag {tag} points to a different commit")
    if release and not existing_tag and (branch == "v2" or not release["draft"]):
        raise ValueError(f"Release {tag} exists without the validated tag")
    if release and release["prerelease"] != (branch == "v2"):
        raise ValueError(f"Release {tag} has the wrong prerelease flag")
    if release and not release["draft"]:
        print(f"Release {tag} already published at {sha}")
        return
    if branch == "main" and not release:
        raise ValueError(f"No matching Release Drafter draft exists for {tag}")
    if remote_ref(f"refs/heads/{branch}") != sha:
        raise ValueError("Branch head changed after validation")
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
        raise ValueError("Branch or tag changed before release creation")
    if branch == "v2":
        if release:
            print(f"Draft prerelease {tag} already exists at {sha}")
        else:
            run(
                "gh",
                "release",
                "create",
                tag,
                "--repo",
                repository,
                "--verify-tag",
                "--draft",
                "--prerelease",
                "--generate-notes",
                "--title",
                tag,
            )
            print(f"Created draft prerelease {tag} at {sha}; publish it manually")
    else:
        current = api(f"repos/{repository}/releases/{release['id']}")
        if current["tag_name"] != tag or not current["draft"] or current["prerelease"]:
            raise ValueError(f"Draft {tag} changed before publication")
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
    parser.add_argument("action", choices=("check", "publish"))
    parser.add_argument("branch", choices=("main", "v2"))
    parser.add_argument("version")
    parser.add_argument("--sha")
    parser.add_argument("--manifest")
    args = parser.parse_args()
    try:
        if args.action == "check":
            validate_version(args.branch, args.version)
            if args.manifest:
                validate_manifest(args.version, args.manifest)
        else:
            if not args.sha:
                raise ValueError("--sha is required for publication")
            publish(
                args.branch, args.version, args.sha, os.environ["GITHUB_REPOSITORY"]
            )
    except (ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Release failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
