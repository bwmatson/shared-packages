"""on_demoted: what a repository plugs in to hear that a backend was just
demoted to draining, so it can tell that backend to hand its work over."""

import asyncio
import logging

import httpx2
import pytest
from shared.auth.settings import settings as auth_settings
from shared_deploy_router import (
    Demotion,
    DemotionCause,
    RouterSettings,
    ServiceConfig,
    build_admin_app,
    build_services,
)

KEY = {"X-Api-Key": "test-admin-key"}


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setattr(auth_settings, "api_key", "test-admin-key")


def admin_client(on_demoted) -> httpx2.AsyncClient:
    services = build_services(
        [ServiceConfig(name="a2a", proxy_port=7110, activity_path="/a", is_idle=bool)]
    )
    app = build_admin_app(services, RouterSettings(admin_port=7111), on_demoted=on_demoted)
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://admin", headers=KEY
    )


async def register(client: httpx2.AsyncClient, name: str) -> httpx2.Response:
    return await client.post(
        "/admin/a2a/backends", json={"name": name, "base_url": f"http://{name}:7110"}
    )


class Recorder:
    def __init__(self) -> None:
        self.demotions: list[Demotion] = []

    async def __call__(self, demotion: Demotion) -> None:
        self.demotions.append(demotion)


def seen(recorder: Recorder) -> list[tuple]:
    return [(d.service_name, d.demoted.name, d.current.name, d.cause) for d in recorder.demotions]


@pytest.mark.asyncio
async def test_registering_over_a_current_backend_reports_it_demoted():
    hook = Recorder()
    async with admin_client(hook) as client:
        await register(client, "old")
        await asyncio.sleep(0)
        assert hook.demotions == []  # nothing was current before

        await register(client, "new")
        await asyncio.sleep(0)

    assert seen(hook) == [("a2a", "old", "new", DemotionCause.REGISTERED)]
    assert hook.demotions[0].demoted.role == "draining"
    assert hook.demotions[0].current.base_url == "http://new:7110"


@pytest.mark.asyncio
async def test_cancelling_a_drain_reports_the_backend_it_replaces_with_its_cause():
    hook = Recorder()
    async with admin_client(hook) as client:
        await register(client, "old")
        await register(client, "bad")
        await client.post("/admin/a2a/backends/old/cancel-drain")
        await asyncio.sleep(0)

    assert seen(hook)[-1] == ("a2a", "bad", "old", DemotionCause.CANCEL_DRAIN)


@pytest.mark.asyncio
async def test_the_response_does_not_wait_for_the_hook():
    released, finished = asyncio.Event(), asyncio.Event()

    async def slow(_: Demotion) -> None:
        await released.wait()
        finished.set()

    async with admin_client(slow) as client:
        await register(client, "old")
        response = await asyncio.wait_for(register(client, "new"), timeout=5)

    assert response.status_code == 200
    assert not finished.is_set()
    released.set()
    await asyncio.wait_for(finished.wait(), timeout=5)


@pytest.mark.asyncio
async def test_a_failing_hook_is_logged_and_the_registration_stands(caplog):
    async def broken(_: Demotion) -> None:
        raise RuntimeError("boom")

    with caplog.at_level(logging.WARNING):
        async with admin_client(broken) as client:
            await register(client, "old")
            response = await register(client, "new")
            await asyncio.sleep(0)
            status = await client.get("/admin/a2a/status")

    assert response.status_code == 200
    assert status.json()["current"]["name"] == "new"
    assert "boom" in caplog.text
