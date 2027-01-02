"""Tests for development script selection."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["develop", "setup"])
def test_modern_container_forwards_script_and_arguments(tmp_path, script):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts" / script, scripts / script)
    modern = tmp_path / ".devcontainer" / "modern"
    modern.mkdir(parents=True)
    (modern / f"{script}.sh").write_text('printf "modern:%s\\n" "$@"\nexit 23\n')
    env = {**os.environ, "BOM_DEVCONTAINER": "modern"}

    result = subprocess.run(
        ["bash", str(scripts / script), "argument with spaces"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 23
    assert result.stdout == "modern:argument with spaces\n"


@pytest.mark.parametrize("script", ["develop", "setup"])
@pytest.mark.parametrize("marker", [None, "legacy"])
def test_other_environments_keep_legacy_behavior(tmp_path, script, marker):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts" / script, scripts / script)
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("python", "hass", "uv"):
        executable = bin_dir / name
        executable.write_text(f'#!/usr/bin/env bash\nprintf "{name}\\n"\n')
        executable.chmod(0o755)
    (tmp_path / "config").mkdir()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
    }
    if marker is None:
        env.pop("BOM_DEVCONTAINER", None)
    else:
        env["BOM_DEVCONTAINER"] = marker

    result = subprocess.run(
        ["bash", str(scripts / script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ("hass\n" if script == "develop" else "uv\n")


def test_modern_devcontainer_sets_detection_marker():
    config = json.loads((ROOT / ".devcontainer/modern/devcontainer.json").read_text())

    assert config["containerEnv"]["BOM_DEVCONTAINER"] == "modern"


@pytest.mark.parametrize("marker", [None, "legacy", "modern"])
@pytest.mark.parametrize("status", [0, 1, 5])
def test_test_script_selects_environment_and_preserves_exit_behavior(
    tmp_path, marker, status
):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts/test", scripts / "test")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    modern_bin = tmp_path / ".venv-bom-2026" / "bin"
    modern_bin.mkdir(parents=True)
    for executable in (bin_dir / "uv", modern_bin / "python"):
        executable.write_text(
            f'#!/usr/bin/env bash\nprintf "%s\\n" "$0" "$@"\nexit {status}\n'
        )
        executable.chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
    }
    if marker is None:
        env.pop("BOM_DEVCONTAINER", None)
    else:
        env["BOM_DEVCONTAINER"] = marker

    result = subprocess.run(
        ["bash", str(scripts / "test")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    command = (
        [str(modern_bin / "python"), "-m", "pytest", "-q"]
        if marker == "modern"
        else [str(bin_dir / "uv"), "run", "--locked", "python", "-m", "pytest", "-q"]
    )
    assert result.stdout.splitlines() == command
    assert result.returncode == (0 if status == 5 else status)


def test_test_script_reports_missing_modern_environment(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(ROOT / "scripts/test", scripts / "test")

    result = subprocess.run(
        ["bash", str(scripts / "test")],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path), "BOM_DEVCONTAINER": "modern"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "run ./scripts/setup first" in result.stderr
