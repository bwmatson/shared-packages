"""Writes a repository's committed copy of a script, and checks that it still
matches the canonical one. Standard library only."""

import difflib
import os
from pathlib import Path

_SCRIPTS = Path(__file__).with_name("scripts")

SCRIPT_NAMES = ("boot-mounts.sh", "fix-docker-socket.sh")

# Run by hand rather than sourced. Named here because an installed package need
# not keep file modes.
_EXECUTABLE = {"fix-docker-socket.sh"}


def script_path(name: str) -> Path:
    """The canonical script called `name`."""
    if name not in SCRIPT_NAMES:
        raise ValueError(f"no script {name!r}; there are: {', '.join(SCRIPT_NAMES)}")
    return _SCRIPTS / name


def sync_script(name: str, directory: Path) -> Path:
    """Writes or refreshes `directory/name` and returns its path. A copy that was
    executable stays so."""
    content = script_path(name).read_bytes()
    directory.mkdir(parents=True, exist_ok=True)
    copy = directory / name
    copy.write_bytes(content)
    if name in _EXECUTABLE:
        mode = copy.stat().st_mode
        # Executable for whoever can read it.
        copy.chmod(mode | (mode & 0o444) >> 2)
    return copy


def _difference(canonical: Path, copy: Path) -> str:
    lines = difflib.unified_diff(
        canonical.read_text().splitlines(keepends=True),
        copy.read_text().splitlines(keepends=True),
        fromfile="canonical",
        tofile=str(copy),
    )
    return "".join(lines)


def _problem(canonical: Path, copy: Path) -> str | None:
    if not copy.is_file():
        return f"{copy} is missing."
    if copy.read_bytes() != canonical.read_bytes():
        return (
            f"{copy} differs from the pinned shared-ops script:\n{_difference(canonical, copy)}\n"
            "A change to the script belongs in shared-packages."
        )
    if canonical.name in _EXECUTABLE and not os.access(copy, os.X_OK):
        return f"{copy} is not executable."
    return None


def assert_script_current(copy: Path) -> None:
    """Fails unless `copy`, a repository's committed script, matches the canonical
    script of the same file name."""
    copy = Path(copy)
    problem = _problem(script_path(copy.name), copy)
    if problem:
        command = f"uv run python -m shared_ops sync {copy.parent} {copy.name}"
        raise AssertionError(f"{problem}\nRefresh it with: {command}")
