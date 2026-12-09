import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/hacs-hassfest.yml"
SHA = "a" * 40


@pytest.fixture
def hacs_run(tmp_path):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = workflow["jobs"]["hacs"]["steps"]
    step = next(
        step for step in steps if step["name"] == "Validate release commit with HACS"
    )
    assert step["env"]["REPOSITORY_REF"] == "${{ inputs.commit }}"
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$@" > "$DOCKER_ARGS"\n'
        'printf "%s\\n" "$REPOSITORY_REF" > "$DOCKER_REF"\n'
        'printf "%s\\n" "$FAKE_HACS_OUTPUT"\n'
        'exit "$FAKE_HACS_EXIT"\n'
    )
    docker.chmod(0o755)

    def run(output, *, ref=SHA, exit_code=0):
        env = {
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "REPOSITORY_REF": ref,
            "GITHUB_REPOSITORY": "owner/repo",
            "INPUT_GITHUB_TOKEN": "test-token",
            "INPUT_CATEGORY": "integration",
            "INPUT_IGNORE": "",
            "DOCKER_ARGS": str(tmp_path / "docker-args"),
            "DOCKER_REF": str(tmp_path / "docker-ref"),
            "FAKE_HACS_OUTPUT": output,
            "FAKE_HACS_EXIT": str(exit_code),
        }
        return subprocess.run(
            ["bash", "-c", step["run"]],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    return run, tmp_path


def test_hacs_release_accepts_only_confirmed_commit(hacs_run):
    run, tmp_path = hacs_run
    result = run(f"Running checks against {SHA}\nAll (10) checks passed")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "docker-ref").read_text().strip() == SHA
    args = (tmp_path / "docker-args").read_text().splitlines()
    assert "-e" in args and "REPOSITORY_REF" in args
    assert any(arg.startswith("ghcr.io/hacs/action@sha256:") for arg in args)


@pytest.mark.parametrize(
    "output",
    [
        "Running checks against " + "b" * 40 + "\nAll (10) checks passed",
        f"Running checks against {SHA}\nRunning checks against main\nAll (10) checks passed",
        f"Running checks against {SHA}\nfalling back to default\nAll (10) checks passed",
        f"Running checks against {SHA}\nAll (0) checks passed",
        f"Running checks against {SHA}",
        "All (10) checks passed",
    ],
)
def test_hacs_release_rejects_unconfirmed_validation(hacs_run, output):
    run, _ = hacs_run
    assert run(output).returncode != 0


def test_hacs_release_rejects_invalid_sha_and_validator_failure(hacs_run):
    run, tmp_path = hacs_run
    assert run("", ref="main").returncode != 0
    assert not (tmp_path / "docker-args").exists()
    assert (
        run(
            f"Running checks against {SHA}\nAll (10) checks passed", exit_code=1
        ).returncode
        != 0
    )
