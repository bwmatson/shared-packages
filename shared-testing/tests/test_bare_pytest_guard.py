"""A bare `pytest` at a workspace root is refused; a named path, or a run from
inside a member, is not."""

import subprocess
import sys
from pathlib import Path

import pytest

CONFTEST = """
from shared_testing import bare_pytest_guard

pytest_collection = bare_pytest_guard("run `poe test` instead")
"""


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    (tmp_path / "conftest.py").write_text(CONFTEST)
    (tmp_path / "member").mkdir()
    (tmp_path / "member" / "test_ok.py").write_text("def test_ok():\n    pass\n")
    return tmp_path


def run_pytest(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-pno:cacheprovider", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("args", [(), ("-q",)])
def test_a_bare_run_at_the_root_is_refused(workspace: Path, args: tuple[str, ...]) -> None:
    result = run_pytest(workspace, *args)

    assert result.returncode == 1
    assert "run `poe test` instead" in result.stdout + result.stderr
    assert "passed" not in result.stdout


def test_a_named_path_runs(workspace: Path) -> None:
    result = run_pytest(workspace, "member")

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_run_from_inside_a_member_runs(workspace: Path) -> None:
    result = run_pytest(workspace / "member")

    assert result.returncode == 0, result.stdout + result.stderr
