"""What hermes' variant of the fake answered and shared-infra's did not: the
bootstrap script fed to a client container, and role and database lookups."""

from test_fake_docker import Docker, client, docker, sql  # noqa: F401


def test_a_script_fed_to_the_client_container_is_accepted_and_logged(docker: Docker) -> None:  # noqa: F811
    result = docker.run(*client("bash", "-s"), stdin="create role a2a;")

    assert result.returncode == 0
    assert docker.calls()[0]["stdin"] == "create role a2a;"
    assert "mount_probes" not in docker.saved()


def test_a_role_exists_only_if_the_state_says_so(docker: Docker) -> None:  # noqa: F811
    lookup = sql("select 1 from pg_roles where rolname = 'a2a'")

    assert docker.run(*lookup).stdout.strip() == ""
    docker.state({"role_exists": True})
    assert docker.run(*lookup).stdout == "1\n"


def test_database_exists_answers_the_lookup_whatever_the_name(docker: Docker) -> None:  # noqa: F811
    lookup = sql("select 1 from pg_database where datname = 'a2a'")

    docker.state({"database_exists": True})
    assert docker.run(*lookup).stdout == "1\n"
    docker.state({"database_exists": False, "databases": ["a2a"]})
    assert docker.run(*lookup).stdout.strip() == ""
