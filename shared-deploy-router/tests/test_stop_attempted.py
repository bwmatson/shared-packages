"""Once a backend's stop has been attempted its container may be stopping or
gone, whatever the call reported: it is never made current again."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest import mock

import httpx2
import pytest
from shared.auth.settings import settings as auth_settings
from shared_deploy_router import (
    RouterSettings,
    ServiceConfig,
    ServiceState,
    admin,
    build_admin_app,
    build_services,
    reaper,
)
from shared_deploy_router.registry import promote

SETTINGS = RouterSettings(admin_port=7111, drain_grace_seconds=600)


@pytest.fixture
def service(monkeypatch) -> ServiceState:
    monkeypatch.setattr(auth_settings, "api_key", "k")
    config = ServiceConfig(name="a2a", proxy_port=7110, activity_path="/a", is_idle=bool)
    return build_services([config])["a2a"]


@pytest.fixture
def client(service) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(
            app=build_admin_app({"a2a": service}, SETTINGS), raise_app_exceptions=False
        ),
        base_url="http://admin/admin/a2a/",
        headers={"X-Api-Key": "k"},
    )


async def register(client: httpx2.AsyncClient, name: str) -> httpx2.Response:
    return await client.post("backends", json={"name": name, "base_url": f"http://{name}"})


async def old_and_idle(service: ServiceState) -> None:
    """`a` draining past its grace period, `b` current."""
    await promote(service, "a", "http://a")
    await promote(service, "b", "http://b")
    service.draining["a"].idle_since = datetime.now(UTC) - timedelta(hours=1)


def probe(idle: bool):
    return mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=idle))


def docker(**kwargs):
    return mock.patch.object(admin.docker_client, "stop_and_remove", new=mock.AsyncMock(**kwargs))


async def assert_refused(client: httpx2.AsyncClient, service: ServiceState) -> None:
    for response in (await register(client, "a"), await client.post("backends/a/cancel-drain")):
        assert response.status_code == 409
        assert "'a'" in response.json()["detail"]
    assert (service.current.name, list(service.draining)) == ("b", ["a"])


@pytest.mark.asyncio
async def test_a_backend_whose_stop_raised_cannot_be_revived(service, client):
    await old_and_idle(service)

    with probe(True), docker(side_effect=httpx2.ReadTimeout("slow")):
        await reaper._sweep_service(service, SETTINGS)

    async with client:
        await assert_refused(client, service)


@pytest.mark.asyncio
async def test_sweeps_retry_the_stop_even_though_the_probe_now_fails(service, client):
    await old_and_idle(service)

    with probe(True), docker(side_effect=httpx2.ReadTimeout("slow")):
        await reaper._sweep_service(service, SETTINGS)
    # a stopped container does not answer its probe, which reads as busy
    with probe(False), docker(side_effect=httpx2.ReadTimeout("slow")) as stop:
        await reaper._sweep_service(service, SETTINGS)
    assert stop.await_count == 1
    with probe(False), docker() as stop:
        await reaper._sweep_service(service, SETTINGS)

    assert stop.await_count == 1
    assert service.draining == {}


@pytest.mark.asyncio
async def test_a_failed_reap_now_marks_the_backend_too(service, client):
    await old_and_idle(service)

    async with client:
        with docker(side_effect=httpx2.ReadError("reset")):
            assert (await client.post("backends/a/reap-now")).status_code == 500
        await assert_refused(client, service)
        with docker():
            assert (await client.post("backends/a/reap-now")).status_code == 200


@pytest.mark.parametrize("failure", [None, httpx2.ReadTimeout("slow")])
@pytest.mark.asyncio
async def test_a_registration_made_during_a_reap_is_refused(service, client, failure):
    await old_and_idle(service)
    stopping, release = asyncio.Event(), asyncio.Event()

    async def slow_stop(*_, **__):
        stopping.set()
        await release.wait()
        if failure:
            raise failure

    async with client:
        with probe(True), docker(side_effect=slow_stop):
            sweep = asyncio.create_task(reaper._sweep_service(service, SETTINGS))
            await asyncio.wait_for(stopping.wait(), timeout=5)
            registration = asyncio.create_task(register(client, "a"))
            await asyncio.sleep(0.05)
            release.set()
            await asyncio.wait_for(sweep, timeout=5)
            response = await asyncio.wait_for(registration, timeout=5)

    assert response.status_code == 409
    assert service.current.name == "b"


@pytest.mark.asyncio
async def test_a_registration_queued_behind_the_stop_of_its_own_name_is_refused(service):
    await promote(service, "a", "http://a")

    app = build_admin_app({"a2a": service}, SETTINGS)
    admin_client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://admin/admin/a2a/",
        headers={"X-Api-Key": "k"},
    )
    with docker():
        async with service.lock:  # queue: demote `a`, stop it, then register it
            queued = [asyncio.create_task(promote(service, "b", "http://b"))]
            await asyncio.sleep(0)
            queued.append(asyncio.create_task(admin_client.post("backends/a/reap-now")))
            await asyncio.sleep(0.05)
            registration = asyncio.create_task(register(admin_client, "a"))
            await asyncio.sleep(0.05)
        await asyncio.wait_for(asyncio.gather(*queued, registration), timeout=5)

    assert registration.result().status_code == 409
    assert service.current.name == "b"


@pytest.mark.asyncio
async def test_a_reaped_name_registers_afresh_once_the_reap_is_over(service, client):
    await old_and_idle(service)

    async with client:
        with probe(True), docker():
            await reaper._sweep_service(service, SETTINGS)
        response = await register(client, "a")

    assert response.status_code == 200
    assert service.current.name == "a"


@pytest.mark.asyncio
async def test_registration_is_never_refused_when_there_is_no_current_backend(service, client):
    """What scripts/deploy.sh does to a restarted router."""
    async with client:
        assert (await register(client, "a")).status_code == 200
