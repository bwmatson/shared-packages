"""A backend name is in a service's registry at most once, and the reaper never
stops the container that is serving as current."""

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
    build_admin_app,
    build_services,
    reaper,
)
from shared_deploy_router.registry import cancel_drain, promote

SETTINGS = RouterSettings(admin_port=7111, drain_grace_seconds=600)


def new_service() -> ServiceState:
    config = ServiceConfig(name="a2a", proxy_port=7110, activity_path="/a", is_idle=bool)
    return build_services([config])["a2a"]


def long_idle(service: ServiceState, name: str) -> None:
    service.draining[name].idle_since = datetime.now(UTC) - timedelta(hours=1)


def names(service: ServiceState) -> tuple[str, list[str]]:
    return service.current.name, list(service.draining)


@pytest.fixture
def stopped():
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=True)),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        yield stop


@pytest.mark.asyncio
async def test_registering_the_current_name_again_updates_it_in_place():
    service = new_service()
    first, _ = await promote(service, "a", "http://a:1")
    registered_at = first.registered_at

    backend, demoted = await promote(service, "a", "http://a:2")

    assert demoted is None
    assert names(service) == ("a", [])
    assert (backend.base_url, backend.activity_url) == ("http://a:2", "http://a:2/a")
    assert (backend.role, backend.registered_at) == ("current", registered_at)


@pytest.mark.asyncio
async def test_registering_a_draining_name_makes_it_current_again():
    service = new_service()
    await promote(service, "a", "http://a:1")
    await promote(service, "b", "http://b:1")

    backend, demoted = await promote(service, "a", "http://a:2")

    assert names(service) == ("a", ["b"])
    assert demoted.name == "b"
    assert (backend.base_url, backend.role) == ("http://a:2", "current")
    assert backend.draining_since is None and backend.idle_since is None


@pytest.mark.asyncio
async def test_the_hook_fires_for_a_revived_name_and_not_for_a_repeated_one(monkeypatch):
    monkeypatch.setattr(auth_settings, "api_key", "k")
    demotions = []

    async def hook(demotion):
        demotions.append((demotion.demoted.name, demotion.current.name))

    app = build_admin_app({"a2a": new_service()}, SETTINGS, on_demoted=hook)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://admin",
        headers={"X-Api-Key": "k"},
    ) as client:
        for name in ("a", "a", "b", "b", "a"):
            response = await client.post(
                "/admin/a2a/backends", json={"name": name, "base_url": f"http://{name}"}
            )
            assert response.status_code == 200
            await asyncio.sleep(0)

    assert demotions == [("a", "b"), ("b", "a")]


@pytest.mark.asyncio
async def test_a_sweep_after_re_registrations_leaves_the_current_backend(stopped):
    service = new_service()
    for name in ("a", "a", "b", "a"):
        await promote(service, name, f"http://{name}")
    long_idle(service, "b")

    await reaper._sweep_service(service, SETTINGS)

    assert [call.args[0] for call in stopped.await_args_list] == ["b"]
    assert names(service) == ("a", [])


@pytest.mark.asyncio
async def test_a_name_re_registered_during_its_probe_is_not_reaped(stopped):
    service = new_service()
    await promote(service, "a", "http://a")
    await promote(service, "b", "http://b")
    long_idle(service, "a")

    async def revive_during_probe(*_):
        await promote(service, "a", "http://a")
        return True

    with mock.patch.object(reaper, "_probe_idle", new=revive_during_probe):
        await reaper._sweep_service(service, SETTINGS)

    stopped.assert_not_awaited()
    assert names(service) == ("a", ["b"])


@pytest.mark.parametrize("revive", ["register", "cancel-drain"])
@pytest.mark.asyncio
async def test_a_waiting_reap_spares_a_backend_revived_and_demoted_again(stopped, revive):
    service = new_service()
    await promote(service, "a", "http://a")
    await promote(service, "b", "http://b")
    long_idle(service, "a")

    async with service.lock:  # queue for the lock: revive, demote, then the reap
        if revive == "register":
            first = promote(service, "a", "http://a")
        else:
            first = cancel_drain(service, "a")
        queued = [
            asyncio.create_task(first),
            asyncio.create_task(promote(service, "c", "http://c")),
            asyncio.create_task(reaper._sweep_service(service, SETTINGS)),
        ]
        for _ in range(3):
            await asyncio.sleep(0)
    await asyncio.wait_for(asyncio.gather(*queued), timeout=5)

    stopped.assert_not_awaited()
    assert names(service) == ("c", ["b", "a"])


@pytest.mark.asyncio
async def test_registering_a_name_mid_reap_waits_for_the_reap_to_finish(stopped):
    service = new_service()
    await promote(service, "a", "http://a")
    await promote(service, "b", "http://b")
    long_idle(service, "a")
    stopping, release = asyncio.Event(), asyncio.Event()

    async def slow_stop(*_, **__):
        stopping.set()
        await release.wait()

    stopped.side_effect = slow_stop
    sweep = asyncio.create_task(reaper._sweep_service(service, SETTINGS))
    await asyncio.wait_for(stopping.wait(), timeout=5)
    registration = asyncio.create_task(promote(service, "a", "http://a"))
    await asyncio.sleep(0)

    assert service.current.name == "b"  # not current while it is being stopped
    release.set()
    await asyncio.wait_for(asyncio.gather(sweep, registration), timeout=5)
    assert names(service) == ("a", ["b"])
    stopped.assert_awaited_once()
