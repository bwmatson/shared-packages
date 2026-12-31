"""Coverage for the admin routes through build_admin_app(): the
X-Api-Key gate, unknown-service 404s, the register -> cancel-drain flow and
reap-now's draining-only guard."""

import pytest
from fastapi.testclient import TestClient
from shared.auth.settings import settings as auth_settings
from shared_deploy_router import (
    RouterSettings,
    ServiceConfig,
    admin,
    build_admin_app,
    build_services,
)

KEY = {"X-Api-Key": "test-admin-key"}


def _register(client, name):
    return client.post(
        "/admin/kg-svc/backends",
        json={"name": name, "base_url": f"http://{name}:9621"},
        headers=KEY,
    )


DOCKER_API = "http://docker.invalid:2375"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth_settings, "api_key", "test-admin-key")
    services = build_services(
        [ServiceConfig(name="kg-svc", proxy_port=9621, activity_path="/a", is_idle=bool)]
    )
    settings = RouterSettings(admin_port=7021, docker_api_base_url=DOCKER_API)
    return TestClient(build_admin_app(services, settings))


def test_admin_routes_reject_missing_or_wrong_key(client):
    assert client.get("/admin/services").status_code == 401
    assert client.get("/admin/services", headers={"X-Api-Key": "nope"}).status_code == 401
    assert client.post("/admin/kg-svc/backends", json={}).status_code == 401


def test_admin_routes_reject_all_requests_when_no_key_configured(client, monkeypatch):
    monkeypatch.setattr(auth_settings, "api_key", "")
    assert client.get("/admin/services", headers={"X-Api-Key": ""}).status_code == 401


def test_health_is_unauthenticated(client):
    assert client.get("/health").status_code == 200


def test_unknown_service_404s_on_every_route(client):
    assert client.get("/admin/nope/status", headers=KEY).status_code == 404
    body = {"name": "b", "base_url": "http://b:9621"}
    assert client.post("/admin/nope/backends", json=body, headers=KEY).status_code == 404
    assert client.post("/admin/nope/backends/b/cancel-drain", headers=KEY).status_code == 404
    assert client.post("/admin/nope/backends/b/reap-now", headers=KEY).status_code == 404


def test_register_then_cancel_drain_swaps_current_and_draining(client):
    for name in ("kg-a", "kg-b"):
        assert _register(client, name).status_code == 200
    status = client.get("/admin/kg-svc/status", headers=KEY).json()
    assert status["current"]["name"] == "kg-b"
    assert [b["name"] for b in status["draining"]] == ["kg-a"]

    assert client.post("/admin/kg-svc/backends/kg-a/cancel-drain", headers=KEY).status_code == 200
    status = client.get("/admin/kg-svc/status", headers=KEY).json()
    assert status["current"]["name"] == "kg-a"
    assert [b["name"] for b in status["draining"]] == ["kg-b"]


def test_cancel_drain_of_non_draining_backend_404s(client):
    _register(client, "kg-a")
    assert client.post("/admin/kg-svc/backends/kg-a/cancel-drain", headers=KEY).status_code == 404
    assert client.post("/admin/kg-svc/backends/ghost/cancel-drain", headers=KEY).status_code == 404


def test_reap_now_refuses_current_backend(client):
    _register(client, "kg-a")
    assert client.post("/admin/kg-svc/backends/kg-a/reap-now", headers=KEY).status_code == 404


def test_reap_now_stops_and_forgets_draining_backend(client, monkeypatch):
    stopped = []

    async def _stop(name, *, docker_api_base_url):
        stopped.append((name, docker_api_base_url))

    monkeypatch.setattr(admin.docker_client, "stop_and_remove", _stop)
    _register(client, "kg-a")
    _register(client, "kg-b")
    resp = client.post("/admin/kg-svc/backends/kg-a/reap-now", headers=KEY)
    assert resp.json() == {"reaped": "kg-a"}
    assert stopped == [("kg-a", DOCKER_API)]
    assert client.get("/admin/kg-svc/status", headers=KEY).json()["draining"] == []
