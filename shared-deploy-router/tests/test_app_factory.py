"""run(): what a repository's main.py calls with its own services and
settings, and the settings it subclasses."""

import asyncio
from unittest import mock

import httpx2
import pytest
import uvicorn
from pydantic import ValidationError
from shared_deploy_router import RouterSettings, ServiceConfig, app, build_services, serve


class Settings(RouterSettings):
    admin_port: int = 7111
    a2a_proxy_port: int = 7110


def service(name: str, port: int) -> ServiceConfig:
    return ServiceConfig(name=name, proxy_port=port, activity_path="/a", is_idle=bool)


def test_the_environment_names_are_the_field_names(monkeypatch):
    for name, value in {
        "ADMIN_PORT": "1",
        "A2A_PROXY_PORT": "2",
        "DOCKER_API_BASE_URL": "http://d:3",
        "POLL_INTERVAL_SECONDS": "4",
        "DRAIN_GRACE_SECONDS": "5",
        "PROXY_READ_TIMEOUT_SECONDS": "6",
        "LOG_LEVEL": "DEBUG",
    }.items():
        monkeypatch.setenv(name, value)

    assert Settings().model_dump() == {
        "admin_port": 1,
        "a2a_proxy_port": 2,
        "docker_api_base_url": "http://d:3",
        "poll_interval_seconds": 4,
        "drain_grace_seconds": 5,
        "proxy_read_timeout_seconds": 6.0,
        "log_level": "DEBUG",
    }


def test_the_defaults_are_the_routers_own(monkeypatch):
    settings = RouterSettings(admin_port=1, _env_file=None)

    assert settings.docker_api_base_url == "http://docker-socket-proxy:2375"
    assert (settings.poll_interval_seconds, settings.drain_grace_seconds) == (20, 600)
    assert settings.proxy_read_timeout_seconds is None
    assert settings.log_level == "INFO"


def test_every_repository_names_its_admin_port(monkeypatch):
    monkeypatch.delenv("ADMIN_PORT", raising=False)

    with pytest.raises(ValidationError):
        RouterSettings(_env_file=None)


def test_services_are_keyed_by_name():
    services = build_services([service("a2a", 7110)])

    assert list(services) == ["a2a"]
    assert services["a2a"].config.proxy_port == 7110
    assert services["a2a"].current is None


@pytest.mark.asyncio
async def test_serve_listens_for_each_service_and_the_admin_api_and_reaps():
    served: list[tuple[str, str, int]] = []
    clients: list[httpx2.AsyncClient] = []
    real_proxy_app = app.build_proxy_app

    async def fake_serve(server: uvicorn.Server) -> None:
        served.append((server.config.app.title, server.config.host, server.config.port))

    def proxy_app(state, client):
        clients.append(client)
        return real_proxy_app(state, client)

    with (
        mock.patch.object(uvicorn.Server, "serve", fake_serve),
        mock.patch.object(app, "build_proxy_app", proxy_app),
        mock.patch.object(app.reaper, "run_forever", new=mock.AsyncMock()) as reap,
    ):
        settings = Settings(proxy_read_timeout_seconds=12)
        await asyncio.wait_for(serve([service("a2a", 7110)], settings), timeout=5)

    assert served == [
        ("deploy-router proxy: a2a", "0.0.0.0", 7110),
        ("deploy-router admin", "0.0.0.0", 7111),
    ]
    services, passed = reap.await_args.args
    assert (list(services), passed) == (["a2a"], settings)
    assert clients[0].timeout == httpx2.Timeout(connect=10.0, read=12, write=30.0, pool=10.0)
    assert clients[0].is_closed
