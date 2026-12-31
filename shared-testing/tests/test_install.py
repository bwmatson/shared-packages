"""install_fake_docker() puts the fake on a directory a test adds to PATH."""

import json
import os
import subprocess
from pathlib import Path

from shared_testing import install_fake_docker


def run_docker(bin_dir: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    state, log = tmp_path / "state.json", tmp_path / "docker.log"
    state.write_text(json.dumps({"containers": [{"id": "c1"}]}))
    return subprocess.run(
        ["bash", "-c", "command -v docker && echo fed | docker ps -q"],
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_DOCKER_STATE": str(state),
            "FAKE_DOCKER_LOG": str(log),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_it_is_what_docker_resolves_to(tmp_path: Path) -> None:
    bin_dir = tmp_path / "a dir" / "bin"

    installed = install_fake_docker(bin_dir)
    result = run_docker(bin_dir, tmp_path)

    assert installed == bin_dir / "docker"
    assert result.stdout == f"{installed}\nc1\n"
    assert json.loads((tmp_path / "docker.log").read_text())["stdin"] == "fed\n"


def test_installing_again_is_harmless(tmp_path: Path) -> None:
    install_fake_docker(tmp_path / "bin")
    install_fake_docker(tmp_path / "bin")

    assert run_docker(tmp_path / "bin", tmp_path).returncode == 0
