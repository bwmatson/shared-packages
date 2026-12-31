"""The fake `docker` CLI, run as the scripts under test run it: a process that
reads its state file and appends to its log."""

import json
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

# Found, not imported: run as a program, it is what the scripts execute.
SCRIPT = Path(find_spec("shared_testing.fake_docker").origin)


class Docker:
    def __init__(self, tmp_path: Path) -> None:
        self.state_file = tmp_path / "state.json"
        self.log_file = tmp_path / "docker.log"
        self.log_file.touch()
        self.state({})

    def state(self, state: dict) -> None:
        self.state_file.write_text(json.dumps(state))

    def saved(self) -> dict:
        return json.loads(self.state_file.read_text())

    def calls(self) -> list[dict]:
        return [json.loads(line) for line in self.log_file.read_text().splitlines()]

    def run(self, *args: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env={
                **os.environ,
                "FAKE_DOCKER_STATE": str(self.state_file),
                "FAKE_DOCKER_LOG": str(self.log_file),
                **env,
            },
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
        )


@pytest.fixture
def docker(tmp_path: Path) -> Docker:
    return Docker(tmp_path)


def client(*tool: str) -> tuple[str, ...]:
    return ("run", "--rm", "-i", "-e", "PGHOST", "postgres:image", *tool)


def sql(statement: str) -> tuple[str, ...]:
    return client("psql", "-d", "postgres", "-Atc", statement)


def test_every_call_is_logged_with_its_stdin_and_port(docker: Docker) -> None:
    docker.run("compose", "ps", stdin="fed in", PGPORT="5999")

    assert docker.calls() == [{"args": ["compose", "ps"], "stdin": "fed in", "pgport": "5999"}]


@pytest.mark.parametrize("tool", ["pg_dump", "pg_dumpall", "pg_isready"])
def test_the_client_tools_succeed_quietly(docker: Docker, tool: str) -> None:
    result = docker.run(*client(tool))

    assert (result.returncode, result.stdout) == (0, "")


def test_the_server_reports_its_cluster_and_databases(docker: Docker) -> None:
    docker.state({"cluster": "700", "databases": ["hermes", "extra"]})

    def answer(statement: str) -> str:
        return docker.run(*sql(statement)).stdout

    assert answer("select system_identifier from pg_control_system()") == "700\n"
    assert answer("select datname from pg_database") == "hermes\nextra\n"
    assert answer("select 1 from pg_database where datname = 'extra'") == "1\n"
    assert answer("select 1 from pg_database where datname = 'absent'") == ""


def test_the_database_list_defaults_to_hermes(docker: Docker) -> None:
    assert docker.run(*sql("select datname from pg_database")).stdout == "hermes\n"


def test_a_probed_host_path_has_a_cluster_only_if_the_state_says_so(docker: Docker) -> None:
    probe = ("run", "--rm", "image", "test", "-f", "/data/PG_VERSION")

    assert docker.run(*probe).returncode == 1
    docker.state({"host_has_cluster": True})
    assert docker.run(*probe).returncode == 0


def test_a_mount_stays_hidden_for_the_stated_number_of_probes(docker: Docker) -> None:
    docker.state({"mounts_hidden_for": 2})
    probe = ("run", "--rm", "image", "test", "-d", "/mnt/disk")

    assert [docker.run(*probe).returncode for _ in range(3)] == [1, 1, 0]
    assert docker.saved()["mount_probes"] == 3


def test_inspect_reports_the_container_state_and_health(docker: Docker) -> None:
    state_format = "{{.State.Status}}, exit code {{.State.ExitCode}}"

    assert docker.run("inspect", "-f", state_format, "c1").stdout == "running, exit code 0\n"
    assert docker.run("inspect", "-f", "{{.State.Health.Status}}", "c1").stdout == "healthy\n"
    docker.state({"container_state": "exited, exit code 1", "health": "starting"})
    assert docker.run("inspect", "-f", state_format, "c1").stdout == "exited, exit code 1\n"
    assert docker.run("inspect", "-f", "{{.State.Health.Status}}", "c1").stdout == "starting\n"


def test_inspect_and_ps_describe_the_stated_containers(docker: Docker) -> None:
    docker.state(
        {"containers": [{"id": "c1", "binds": ["/a", "/b"], "started": "T", "service": "db"}]}
    )

    assert docker.run("ps", "-aq").stdout == "c1\n"
    assert docker.run("inspect", "-f", "{{range .Mounts}}", "c1").stdout == "/a\n/b\n"
    assert docker.run("inspect", "-f", "{{.State.StartedAt}}", "c1").stdout == "T\n"
    label = '{{index .Config.Labels "com.docker.compose.service"}}'
    assert docker.run("inspect", "-f", label, "c1").stdout == "db\n"


def test_logs_are_the_stated_lines_cut_to_the_tail(docker: Docker) -> None:
    docker.state({"logs": ["one", "two", "three"]})

    assert docker.run("logs", "c1").stdout == "one\ntwo\nthree\n"
    assert docker.run("logs", "-t", "--tail", "2", "c1").stdout == "two\nthree\n"


def test_a_build_fails_only_when_told_to(docker: Docker) -> None:
    assert docker.run("compose", "build", "app").returncode == 0
    docker.state({"build_fails": True})
    result = docker.run("compose", "build", "app")

    assert result.returncode == 1
    assert "failed to solve" in result.stderr


def test_exec_health_check_and_server_queries(docker: Docker) -> None:
    docker.state({"cluster": "700", "rows": 12})

    assert docker.run("exec", "app", "python3", "-c", "x").returncode == 0
    assert docker.run("exec", "-i", "db", "psql", "-Atc", "system_identifier").stdout == "700\n"
    assert docker.run("exec", "db", "psql", "-Atc", "pg_relation_size").stdout == "12\n"
    docker.state({"unhealthy": True})
    assert docker.run("exec", "app", "python3", "-c", "x").returncode == 1


def test_a_restore_sets_the_row_count_and_can_report_errors(docker: Docker) -> None:
    docker.state({"rows": 0, "rows_after_restore": 9})
    assert docker.run("exec", "-i", "db", "pg_restore").returncode == 0
    assert docker.saved()["rows"] == 9

    docker.state({"restore_errors": True})
    assert docker.run("exec", "-i", "db", "pg_restore").returncode == 1


def test_recreating_the_database_applies_the_state_after_recreate(docker: Docker) -> None:
    docker.state({"cluster": "1", "after_recreate": {"cluster": "2"}})

    docker.run("compose", "up", "-d", "--force-recreate", "--no-deps", "app")
    assert docker.saved()["cluster"] == "1"
    docker.run("compose", "up", "-d", "--force-recreate", "--no-deps", "db")
    assert docker.saved()["cluster"] == "2"
