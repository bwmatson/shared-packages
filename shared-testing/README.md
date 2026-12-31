# shared-testing

Test helpers used by more than one repository. Depends on pytest; the fake
`docker` itself uses the standard library only.

## The bare `pytest` guard

For a workspace whose members each have a top-level `src` package: one
environment holding them all would resolve one member's `src` from another's
tests. In the root `conftest.py`:

```python
from shared_testing import bare_pytest_guard

pytest_collection = bare_pytest_guard("Bare `pytest` does not work here. Run `poe test`.")
```

A `pytest` with no path, run from the root, exits with that message. A named path,
or a run from inside a member, is not affected. Any argument not starting with
`-` counts as a path, an option's value included, so `pytest -k foo`,
`pytest -m e2e` or `pytest -p x` at the root gets past the guard.

pytest loads the root `conftest.py` in a member's run too, when the root is its
rootdir, so every environment that runs tests needs `shared-testing`.

## The fake `docker` CLI

For tests that run a boot, deploy, backup or database-bootstrap script with no
Docker behind it. `install_fake_docker` writes an executable `docker` into a
directory the test puts first on `PATH`:

```python
from shared_testing import install_fake_docker

install_fake_docker(tmp_path / "bin")
env = {
    **os.environ,
    "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
    "FAKE_DOCKER_STATE": str(tmp_path / "state.json"),  # must exist: JSON object
    "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"),
}
```

It answers from the state file, and appends one JSON line per call to the log:
`{"args": [...], "stdin": "...", "pgport": "..." | null}`. The state keys are
listed in [fake_docker.py](shared_testing/fake_docker.py).

```toml
[dependency-groups]
dev = ["shared-testing"]

[tool.uv.sources]
shared-testing = { git = "https://github.com/bwmatson/shared-packages.git", subdirectory = "shared-testing", rev = "<sha>" }
```
