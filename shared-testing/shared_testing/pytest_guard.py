"""Refuses a bare `pytest` at a workspace root, where members that share one
environment would import each other's top-level packages."""

from collections.abc import Callable

import pytest


def bare_pytest_guard(message: str) -> Callable[[pytest.Session], None]:
    """A `pytest_collection` hook for the root conftest.py. A run started in the
    root directory with no path argument exits with `message`.

    Any argument not starting with "-" counts as a path, an option's value
    included, so `pytest -k foo`, `-m e2e` or `-p x` gets past the guard."""

    def pytest_collection(session: pytest.Session) -> None:
        invocation = session.config.invocation_params
        explicit_paths = [arg for arg in invocation.args if not arg.startswith("-")]
        if explicit_paths or invocation.dir != session.config.rootpath:
            return
        pytest.exit(message, returncode=1)

    return pytest_collection
