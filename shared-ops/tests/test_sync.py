"""A repository keeps a committed copy of each script: `sync` writes it and
`assert_script_current` says when it is out of date."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from shared_ops import SCRIPT_NAMES, assert_script_current, script_path, sync_script


def executable(path: Path) -> bool:
    return os.access(path, os.X_OK)


def test_the_scripts_shipped() -> None:
    assert SCRIPT_NAMES == ("boot-mounts.sh", "fix-docker-socket.sh")
    for name in SCRIPT_NAMES:
        assert script_path(name).is_file()


def test_an_unknown_script_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="boot-mounts.sh, fix-docker-socket.sh"):
        sync_script("nope.sh", tmp_path)


@pytest.mark.parametrize("name", ["boot-mounts.sh", "fix-docker-socket.sh"])
def test_a_synced_copy_is_current(tmp_path: Path, name: str) -> None:
    copy = sync_script(name, tmp_path / "scripts")

    assert copy == tmp_path / "scripts" / name
    assert copy.read_bytes() == script_path(name).read_bytes()
    assert_script_current(copy)


def test_the_socket_fix_is_written_executable(tmp_path: Path) -> None:
    assert executable(sync_script("fix-docker-socket.sh", tmp_path))


def test_a_sourced_script_is_not_made_executable(tmp_path: Path) -> None:
    assert not executable(sync_script("boot-mounts.sh", tmp_path))


def test_refreshing_keeps_the_copys_executable_bit(tmp_path: Path) -> None:
    copy = tmp_path / "boot-mounts.sh"
    copy.write_text("old\n")
    copy.chmod(0o755)

    sync_script("boot-mounts.sh", tmp_path)

    assert executable(copy)
    assert_script_current(copy)


def test_an_edited_copy_fails_with_the_difference_and_the_fix(tmp_path: Path) -> None:
    copy = sync_script("boot-mounts.sh", tmp_path)
    copy.write_text(copy.read_text() + "echo edited\n")

    with pytest.raises(AssertionError) as failure:
        assert_script_current(copy)

    message = str(failure.value)
    assert "+echo edited" in message
    assert f"uv run python -m shared_ops sync {tmp_path} boot-mounts.sh" in message


def test_a_missing_copy_fails(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="uv run python -m shared_ops sync"):
        assert_script_current(tmp_path / "boot-mounts.sh")


def test_a_copy_that_lost_its_executable_bit_fails(tmp_path: Path) -> None:
    copy = sync_script("fix-docker-socket.sh", tmp_path)
    copy.chmod(0o644)

    with pytest.raises(AssertionError, match="not executable"):
        assert_script_current(copy)


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "shared_ops", *args], capture_output=True, text=True, timeout=30
    )


def test_the_command_writes_the_copies(tmp_path: Path) -> None:
    result = run_cli("sync", str(tmp_path), "boot-mounts.sh", "fix-docker-socket.sh")

    assert result.returncode == 0, result.stderr
    assert_script_current(tmp_path / "boot-mounts.sh")
    assert_script_current(tmp_path / "fix-docker-socket.sh")


def test_the_command_writes_nothing_if_any_name_is_unknown(tmp_path: Path) -> None:
    result = run_cli("sync", str(tmp_path), "boot-mounts.sh", "nope.sh")

    assert result.returncode == 2
    assert "nope.sh" in result.stderr
    assert not list(tmp_path.iterdir())
