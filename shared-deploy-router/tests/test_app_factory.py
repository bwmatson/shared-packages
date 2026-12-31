"""serve() and run(), which a repository's main.py calls with its own services,
settings and hook, and the settings it subclasses."""

import asyncio
import http.server
import threading
from collections.abc import Awaitable, Callable
from unittest import mock

import httpx2
import pytest
import uvicorn
from pydantic import ValidationError
from shared.auth.settings import settings as auth_settings
from shared_deploy_router import (
    Demotion,
    RouterSettings,
    ServiceConfig,
    app,
    build_services,
    run,
    serve,
)

ENV_NAMES = (
    "ADMIN_PORT",
    "A2A_PROXY_PORT",
    "DOCKER_API_BASE_URL",
    "POLL_INTERVAL_SECONDS",
    "DRAIN_GRACE_SECONDS",
    "PROXY_READ_TIMEOUT_SECONDS",
    "LOG_LEVEL",
)


class Settings(RouterSettings):
    admin_port: int = 7111
    a2a_proxy_port: int = 7110


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def service(name: str, port: int) -> ServiceConfig:
    return ServiceConfig(name=name, proxy_port=port, activity_path="/a", is_idle=bool)


def test_the_environment_names_are_the_field_names(monkeypatch):
    for name, value in zip(
        ENV_NAMES, ["1", "2", "http://d:3", "4", "5", "6", "DEBUG"], strict=True
    ):
        monkeypatch.setenv(name, value)

    assert Settings(_env_file=None).model_dump() == {
        "admin_port": 1,
        "a2a_proxy_port": 2,
        "docker_api_base_url": "http://d:3",
        "poll_interval_seconds": 4,
        "drain_grace_seconds": 5,
        "proxy_read_timeout_seconds": 6.0,
        "log_level": "DEBUG",
    }


def test_the_defaults_are_the_routers_own():
    settings = RouterSettings(admin_port=1, _env_file=None)

    assert settings.docker_api_base_url == "http://docker-socket-proxy:2375"
    assert (settings.poll_interval_seconds, settings.drain_grace_seconds) == (20, 600)
    assert settings.proxy_read_timeout_seconds is None
    assert settings.log_level == "INFO"


def test_every_repository_names_its_admin_port():
    with pytest.raises(ValidationError):
        RouterSettings(_env_file=None)


def test_services_are_keyed_by_name():
    services = build_services([service("a2a", 7110)])

    assert list(services) == ["a2a"]
    assert services["a2a"].config.proxy_port == 7110
    assert services["a2a"].current is None


class Served:
    """Stands in for the listening and the reaping: while serve() is up, `use`
    is given the apps it built, keyed by title."""

    def __init__(self, use: Callable[["Served"], Awaitable[None]] | None = None) -> None:
        self.use = use
        self.listening: list[tuple[str, str, int]] = []
        self.apps: dict = {}
        self.reaping: tuple = ()

    def patches(self):
        async def fake_serve(server: uvicorn.Server) -> None:
            title = server.config.app.title
            self.listening.append((title, server.config.host, server.config.port))
            self.apps[title] = server.config.app

        async def reap(*args) -> None:
            self.reaping = args
            if self.use:
                await self.use(self)

        return (
            mock.patch.object(uvicorn.Server, "serve", fake_serve),
            mock.patch.object(app.reaper, "run_forever", reap),
        )

    def client(self, title: str) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.apps[title]),
            base_url="http://router",
            headers={"X-Api-Key": "k"},
        )


@pytest.mark.asyncio
async def test_serve_listens_for_each_service_and_the_admin_api_and_reaps():
    served, clients = Served(), []
    real_proxy_app = app.build_proxy_app

    def proxy_app(state, client):
        clients.append(client)
        return real_proxy_app(state, client)

    settings = Settings(proxy_read_timeout_seconds=12)
    listen, reap = served.patches()
    with listen, reap, mock.patch.object(app, "build_proxy_app", proxy_app):
        await asyncio.wait_for(serve([service("a2a", 7110)], settings), timeout=5)

    assert served.listening == [
        ("deploy-router proxy: a2a", "0.0.0.0", 7110),
        ("deploy-router admin", "0.0.0.0", 7111),
    ]
    services, passed = served.reaping
    assert (list(services), passed) == (["a2a"], settings)
    assert clients[0].timeout == httpx2.Timeout(connect=10.0, read=12, write=30.0, pool=10.0)
    assert clients[0].is_closed


class Backend(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = str(self.server.server_port).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def backend_port(monkeypatch):
    monkeypatch.setattr(auth_settings, "api_key", "k")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


async def register_twice(served: Served, port: int) -> None:
    async with served.client("deploy-router admin") as admin:
        for name in ("old", "new"):
            response = await admin.post(
                "/admin/a2a/backends",
                json={"name": name, "base_url": f"http://127.0.0.1:{port}"},
            )
            assert response.status_code == 200
    await asyncio.sleep(0)


class Hook:
    def __init__(self) -> None:
        self.demoted: list[str] = []

    async def __call__(self, demotion: Demotion) -> None:
        self.demoted.append(demotion.demoted.name)


@pytest.mark.asyncio
async def test_the_proxy_serve_builds_routes_to_what_its_admin_api_registered(backend_port):
    answers = []

    async def use(served: Served) -> None:
        await register_twice(served, backend_port)
        async with served.client("deploy-router proxy: a2a") as proxy:
            answers.append((await proxy.get("/x")).text)

    listen, reap = Served(use).patches()
    with listen, reap:
        await asyncio.wait_for(serve([service("a2a", 7110)], Settings()), timeout=5)

    assert answers == [str(backend_port)]


@pytest.mark.asyncio
async def test_serve_gives_its_admin_api_the_hook(backend_port):
    hook = Hook()
    listen, reap = Served(lambda served: register_twice(served, backend_port)).patches()
    with listen, reap:
        await asyncio.wait_for(
            serve([service("a2a", 7110)], Settings(), on_demoted=hook), timeout=5
        )

    assert hook.demoted == ["old"]


def test_run_configures_logging_at_the_settings_level():
    listen, reap = Served().patches()
    with listen, reap, mock.patch.object(app, "configure_logging") as configure:
        run([service("a2a", 7110)], Settings(log_level="DEBUG"))

    configure.assert_called_once_with("DEBUG")


def test_run_serves_with_the_hook(backend_port):
    hook = Hook()
    listen, reap = Served(lambda served: register_twice(served, backend_port)).patches()
    with listen, reap, mock.patch.object(app, "configure_logging"):
        run([service("a2a", 7110)], Settings(), on_demoted=hook)

    assert hook.demoted == ["old"]
