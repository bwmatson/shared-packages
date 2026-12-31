#!/usr/bin/env python3
"""A stand-in for the `docker` CLI, for tests of boot, deploy, backup and
database-bootstrap scripts.

It answers the handful of commands those scripts run from a JSON state file
(FAKE_DOCKER_STATE), updating it the way the real thing would change — a
recreated database container comes back on whichever cluster the state says
its data directory holds — and appends every invocation to FAKE_DOCKER_LOG.
Anything it does not know succeeds quietly.

State keys, all optional until a command needs them:

- cluster: the Postgres system identifier
- databases (default ["hermes"]), database_exists, role_exists: what lookups
  through the client container find; database_exists, when present, answers any
  database lookup on its own
- host_has_cluster, mounts_hidden_for: what a probe of a host path finds
- containers: [{id, binds, started, service}], for `ps` and `inspect`
- container_state, health, unhealthy, logs, build_fails: a deployment's progress
- rows, rows_after_restore, restore_errors: a restore
- after_recreate: merged into the state when `db` is force-recreated

It uses the standard library only: it is run as a program.
"""

import json
import os
import sys
from pathlib import Path

_CLIENT_TOOLS = {"psql", "pg_dump", "pg_dumpall", "pg_isready"}


def _load() -> dict:
    return json.loads(Path(os.environ["FAKE_DOCKER_STATE"]).read_text())


def _save(state: dict) -> None:
    Path(os.environ["FAKE_DOCKER_STATE"]).write_text(json.dumps(state))


def _record(argv: list[str]) -> None:
    stdin = "" if sys.stdin.isatty() else sys.stdin.read()
    entry = {"args": argv, "stdin": stdin, "pgport": os.environ.get("PGPORT")}
    with Path(os.environ["FAKE_DOCKER_LOG"]).open("a") as log:
        log.write(json.dumps(entry) + "\n")


def _find_database(sql: str, state: dict) -> None:
    if "database_exists" in state:
        print(1 if state["database_exists"] else "")
        return
    databases = state.get("databases", ["hermes"])
    if "datname = '" not in sql:
        print("\n".join(databases))
    elif sql.split("datname = '")[1].split("'")[0] in databases:
        print(1)


def _client_query(sql: str, state: dict) -> None:
    if "system_identifier" in sql:
        print(state["cluster"])
    elif "pg_database" in sql:
        _find_database(sql, state)
    elif "pg_roles" in sql:
        print(1 if state.get("role_exists") else "")


def _client_tool(command: list[str], state: dict) -> int:
    """scripts/pg.sh's client container: `run --rm -i -e ... IMAGE TOOL ARGS`.
    The server always answers."""
    if command[0] == "psql" and "-Atc" in command:
        _client_query(command[command.index("-Atc") + 1], state)
    return 0


def _probe_host(path: str, state: dict) -> int:
    if path.endswith("/PG_VERSION"):
        return 0 if state.get("host_has_cluster") else 1
    state["mount_probes"] = state.get("mount_probes", 0) + 1
    _save(state)
    return 0 if state["mount_probes"] > state.get("mounts_hidden_for", 0) else 1


def _run(argv: list[str], state: dict) -> int:
    tool = next((i for i, arg in enumerate(argv) if arg in _CLIENT_TOOLS), None)
    if tool is not None:
        return _client_tool(argv[tool:], state)
    if argv[-2:] == ["bash", "-s"]:  # a script fed to the client container
        return 0
    return _probe_host(argv[-1], state)


def _inspect(argv: list[str], state: dict) -> int:
    fmt = argv[2]
    if "{{.State.Status}}" in fmt and "ExitCode" in fmt:
        print(state.get("container_state", "running, exit code 0"))
    elif "Health.Status" in fmt:
        print(state.get("health", "healthy"))
    else:
        _describe(fmt, next(c for c in state.get("containers", []) if c["id"] == argv[3]))
    return 0


def _describe(fmt: str, container: dict) -> None:
    if ".Mounts" in fmt:
        for source in container.get("binds", []):
            print(source)
    elif "StartedAt" in fmt:
        print(container["started"])
    elif "compose.service" in fmt:
        print(container["service"])


def _logs(argv: list[str], state: dict) -> int:
    lines = state.get("logs", [])
    tail = int(argv[argv.index("--tail") + 1]) if "--tail" in argv else len(lines)
    print("\n".join(lines[-tail:]))
    return 0


def _ps(argv: list[str], state: dict) -> int:
    for container in state.get("containers", []):
        print(container["id"])
    return 0


def _exec_query(command: list[str], state: dict) -> int:
    sql = command[command.index("-Atc") + 1]
    if "system_identifier" in sql:
        print(state["cluster"])
    elif "pg_relation_size" in sql:
        print(state["rows"])
    return 0


def _restore(state: dict) -> int:
    state["rows"] = state.get("rows_after_restore", 0)
    _save(state)
    return 1 if state.get("restore_errors") else 0


def _exec(argv: list[str], state: dict) -> int:
    command = [a for a in argv[1:] if a != "-i"]
    tool = command[1]
    if tool == "python3":  # a health check inside the container
        return 1 if state.get("unhealthy") else 0
    if tool == "psql" and "-Atc" in command:
        return _exec_query(command, state)
    if tool == "pg_restore":
        return _restore(state)
    return 0


def _recreate(argv: list[str], state: dict) -> None:
    recreated = argv[argv.index("--no-deps") + 1 :]
    if "db" in recreated and "after_recreate" in state:
        state.update(state["after_recreate"])
        _save(state)


def _compose(argv: list[str], state: dict) -> int:
    if argv[1:2] == ["build"] and state.get("build_fails"):
        print("failed to solve: build error", file=sys.stderr)
        return 1
    if argv[1:2] == ["up"] and "--force-recreate" in argv:
        _recreate(argv, state)
    return 0


_COMMANDS = {
    "run": _run,
    "inspect": _inspect,
    "logs": _logs,
    "ps": _ps,
    "exec": _exec,
    "compose": _compose,
}


def main(argv: list[str]) -> int:
    _record(argv)
    state = _load()
    command = _COMMANDS.get(argv[0]) if argv else None
    return command(argv, state) if command else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
