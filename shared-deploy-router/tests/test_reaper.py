"""Coverage for reaper.py's `_sweep_service` — the reap state machine
itself has zero test coverage despite its own module docstring documenting
exactly the failure modes it's designed around: a probe that errors/times
out/500s must never be treated as idle (fail-closed), the idle timer must
reset on any busy reading rather than accumulate across gaps, and a backend
reaped-or-cancel-drained concurrently by another coroutine must not be
stopped twice.
"""

from datetime import UTC, datetime, timedelta
from unittest import mock

import httpx2
import pytest
from shared_deploy_router import Backend, RouterSettings, ServiceConfig, ServiceState, reaper

GRACE_S = 600
SETTINGS = RouterSettings(admin_port=7021, drain_grace_seconds=GRACE_S)


def _service_with_draining_backend(
    idle_since: datetime | None = None,
) -> tuple[ServiceState, Backend]:
    config = ServiceConfig(
        name="a2a",
        proxy_port=9901,
        activity_path="/internal/activity",
        is_idle=lambda body: body["idle"],
    )
    service = ServiceState(config=config)
    backend = Backend(
        name="a2a-app-old",
        base_url="http://old:9901",
        activity_url="http://old:9901/internal/activity",
        role="draining",
        registered_at=datetime.now(UTC),
        draining_since=datetime.now(UTC),
        idle_since=idle_since,
    )
    service.draining[backend.name] = backend
    return service, backend


@pytest.mark.asyncio
async def test_probe_busy_resets_idle_since_without_reaping():
    service, backend = _service_with_draining_backend(
        idle_since=datetime.now(UTC) - timedelta(hours=1)
    )
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=False)),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    assert backend.idle_since is None
    assert backend.name in service.draining
    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_idle_for_first_time_starts_timer_without_reaping():
    service, backend = _service_with_draining_backend(idle_since=None)
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=True)),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    assert backend.idle_since is not None
    assert backend.name in service.draining
    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_idle_backend_not_reaped_before_grace_period_elapses():
    barely_idle = datetime.now(UTC) - timedelta(seconds=GRACE_S - 5)
    service, backend = _service_with_draining_backend(idle_since=barely_idle)
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=True)),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    assert backend.name in service.draining
    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_idle_backend_reaped_once_grace_period_elapses():
    long_idle = datetime.now(UTC) - timedelta(seconds=GRACE_S + 5)
    service, backend = _service_with_draining_backend(idle_since=long_idle)
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=True)),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    stop.assert_awaited_once_with(backend.name, docker_api_base_url=SETTINGS.docker_api_base_url)
    assert backend.name not in service.draining


@pytest.mark.asyncio
async def test_reap_skipped_if_backend_already_removed_concurrently():
    """If another coroutine (e.g. admin.cancel_drain) pops the backend out
    of service.draining between the elapsed-time check and this coroutine
    acquiring the lock, _sweep_service must not stop/remove a container
    that's no longer this backend's to manage — the exact race its own
    'reaped or cancel-drained concurrently' comment calls out."""
    long_idle = datetime.now(UTC) - timedelta(seconds=GRACE_S + 5)
    service, backend = _service_with_draining_backend(idle_since=long_idle)

    async def _probe_idle_and_race(*_args, **_kwargs) -> bool:
        # Simulate the concurrent removal happening during this awaited call.
        service.draining.pop(backend.name, None)
        return True

    with (
        mock.patch.object(reaper, "_probe_idle", new=_probe_idle_and_race),
        mock.patch.object(reaper.docker_client, "stop_and_remove", new=mock.AsyncMock()) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_reap_failure_leaves_backend_draining_for_retry_next_sweep():
    long_idle = datetime.now(UTC) - timedelta(seconds=GRACE_S + 5)
    service, backend = _service_with_draining_backend(idle_since=long_idle)
    with (
        mock.patch.object(reaper, "_probe_idle", new=mock.AsyncMock(return_value=True)),
        mock.patch.object(
            reaper.docker_client,
            "stop_and_remove",
            new=mock.AsyncMock(side_effect=RuntimeError("boom")),
        ) as stop,
    ):
        await reaper._sweep_service(service, SETTINGS)

    stop.assert_awaited_once_with(backend.name, docker_api_base_url=SETTINGS.docker_api_base_url)
    assert backend.name in service.draining


@pytest.mark.asyncio
async def test_probe_idle_treats_http_error_as_busy():
    service = ServiceState(
        config=ServiceConfig(
            name="a2a",
            proxy_port=9901,
            activity_path="/internal/activity",
            is_idle=lambda body: True,
        )
    )
    backend = Backend(
        name="a2a-app-old",
        base_url="http://old:9901",
        activity_url="http://old:9901/internal/activity",
        role="draining",
        registered_at=datetime.now(UTC),
    )

    fake_response = mock.Mock()
    fake_response.raise_for_status = mock.Mock(
        side_effect=httpx2.HTTPStatusError(
            "500", request=mock.Mock(), response=mock.Mock(status_code=500)
        )
    )
    fake_client = mock.AsyncMock()
    fake_client.get = mock.AsyncMock(return_value=fake_response)
    fake_client.__aenter__ = mock.AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = mock.AsyncMock(return_value=False)

    with mock.patch.object(reaper, "HTTPAsyncClient", return_value=fake_client):
        idle = await reaper._probe_idle(service, backend)

    assert idle is False


@pytest.mark.asyncio
async def test_probe_idle_sends_service_configured_activity_headers():
    """kg-svc's activity path is LightRAG's own /documents/pipeline_status,
    gated behind X-API-Key when LIGHTRAG_API_KEY is set — the reaper must
    forward it or every probe 403s and the backend is never reaped."""
    service = ServiceState(
        config=ServiceConfig(
            name="kg-svc",
            proxy_port=9621,
            activity_path="/documents/pipeline_status",
            is_idle=lambda body: True,
            activity_headers={"X-API-Key": "secret"},
        )
    )
    backend = Backend(
        name="kg-svc-app-old",
        base_url="http://old:9621",
        activity_url="http://old:9621/documents/pipeline_status",
        role="draining",
        registered_at=datetime.now(UTC),
    )

    fake_response = mock.Mock()
    fake_response.raise_for_status = mock.Mock()
    fake_response.json = mock.Mock(return_value={})
    fake_client = mock.AsyncMock()
    fake_client.get = mock.AsyncMock(return_value=fake_response)
    fake_client.__aenter__ = mock.AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = mock.AsyncMock(return_value=False)

    with mock.patch.object(reaper, "HTTPAsyncClient", return_value=fake_client):
        await reaper._probe_idle(service, backend)

    fake_client.get.assert_awaited_once_with(backend.activity_url, headers={"X-API-Key": "secret"})


@pytest.mark.asyncio
async def test_probe_idle_treats_connect_error_as_busy():
    service = ServiceState(
        config=ServiceConfig(
            name="a2a",
            proxy_port=9901,
            activity_path="/internal/activity",
            is_idle=lambda body: True,
        )
    )
    backend = Backend(
        name="a2a-app-old",
        base_url="http://old:9901",
        activity_url="http://old:9901/internal/activity",
        role="draining",
        registered_at=datetime.now(UTC),
    )

    fake_client = mock.AsyncMock()
    fake_client.get = mock.AsyncMock(side_effect=httpx2.ConnectError("refused"))
    fake_client.__aenter__ = mock.AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = mock.AsyncMock(return_value=False)

    with mock.patch.object(reaper, "HTTPAsyncClient", return_value=fake_client):
        idle = await reaper._probe_idle(service, backend)

    assert idle is False
