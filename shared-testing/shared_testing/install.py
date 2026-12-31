"""Puts the fakes on a directory that a test adds to PATH."""

import shlex
import sys
from pathlib import Path

_FAKE_DOCKER = Path(__file__).with_name("fake_docker.py")


def install_fake_docker(bin_dir: Path) -> Path:
    """Writes an executable `docker` into `bin_dir` that runs the fake under
    this interpreter, and returns its path. The process needs FAKE_DOCKER_STATE
    and FAKE_DOCKER_LOG in its environment; see shared_testing.fake_docker.

    A written launcher, not a symlink to the module: installing a wheel does
    not make a module executable."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    launcher = bin_dir / "docker"
    command = shlex.join([sys.executable, str(_FAKE_DOCKER)])
    launcher.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    launcher.chmod(0o755)
    return launcher
