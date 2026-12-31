# shared-ops

The canonical copies of shell scripts that more than one repository runs.
Standard library only.

| Script | What |
|---|---|
| `boot-mounts.sh` | sourced by a boot script: recreates containers that Docker Desktop started before their bind mounts were visible |
| `fix-docker-socket.sh` | run by hand: restores `/var/run/docker.sock` when Docker Desktop's WSL integration did not finish |

Neither booting nor repairing the Docker socket should need a Python environment,
so each repository commits its own copy of the scripts it uses. Change a script
here, never in a copy. The behaviour tests here cover `boot-mounts.sh` only;
`fix-docker-socket.sh` has only the tests of its copying and checking.

## In a repository that uses them

```toml
[dependency-groups]
dev = ["shared-ops"]

[tool.uv.sources]
shared-ops = { git = "https://github.com/bwmatson/shared-packages.git", subdirectory = "shared-ops", rev = "<sha>" }
```

Write or refresh the copies, after adding the dependency and after moving its pin:

```bash
uv run python -m shared_ops sync scripts boot-mounts.sh fix-docker-socket.sh
```

A copy of `fix-docker-socket.sh` is made executable; otherwise a copy keeps the
mode it had.

One test keeps the copies current. It fails with the difference and the command
to run:

```python
from pathlib import Path

from shared_ops import assert_script_current

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def test_the_committed_scripts_are_current() -> None:
    assert_script_current(SCRIPTS / "boot-mounts.sh")
    assert_script_current(SCRIPTS / "fix-docker-socket.sh")
```
