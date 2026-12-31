"""Background sweep: for every draining backend, poll its own activity
probe and reap (stop+remove, via docker_client) only once it has reported
continuously idle for `drain_grace_seconds`. A probe that errors,
times out, or 500s counts as "busy" for that sweep — never as idle — so a
backend we can't currently ask is never assumed safe to kill.
"""

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime

from shared.http import HTTPAsyncClient

from shared_deploy_router import docker_client
from shared_deploy_router.registry import Backend, ServiceState
from shared_deploy_router.settings import RouterSettings

logger = logging.getLogger(__name__)


async def _probe_idle(service: ServiceState, backend: Backend) -> bool:
    try:
        async with HTTPAsyncClient(timeout=10.0) as client:
            resp = await client.get(backend.activity_url, headers=service.config.activity_headers)
        resp.raise_for_status()
        return service.config.is_idle(resp.json())
    except Exception:
        logger.warning(
            "activity probe failed for %s (%s) — treating as busy",
            backend.name,
            backend.activity_url,
            exc_info=True,
        )
        return False


def _is_draining(service: ServiceState, backend: Backend) -> bool:
    """Whether this very registration is still draining, not merely its name."""
    return service.draining.get(backend.name) is backend


async def _reap(
    service: ServiceState, backend: Backend, idle_for: float, docker_api_base_url: str
) -> None:
    async with service.lock:
        # While this waited for the lock the name may have been reaped, made
        # current again, or since demoted afresh (which clears idle_since).
        if not _is_draining(service, backend) or backend.idle_since is None:
            return
        try:
            await docker_client.stop_and_remove(
                backend.name, docker_api_base_url=docker_api_base_url
            )
        except Exception:
            logger.exception("failed to reap %s — will retry next sweep", backend.name)
            return
        service.draining.pop(backend.name, None)
        logger.info(
            "reaped %s for %s after %.0fs idle", backend.name, service.config.name, idle_for
        )


async def _sweep_backend(
    service: ServiceState, backend: Backend, now: datetime, settings: RouterSettings
) -> None:
    idle = await _probe_idle(service, backend)
    if not _is_draining(service, backend):
        return  # re-registered or removed during the probe
    if not idle:
        backend.idle_since = None
        return
    if backend.idle_since is None:
        backend.idle_since = now
        return
    idle_for = (now - backend.idle_since).total_seconds()
    if idle_for >= settings.drain_grace_seconds:
        await _reap(service, backend, idle_for, settings.docker_api_base_url)


async def _sweep_service(service: ServiceState, settings: RouterSettings) -> None:
    now = datetime.now(UTC)
    for backend in list(service.draining.values()):
        await _sweep_backend(service, backend, now, settings)


async def run_forever(services: Mapping[str, ServiceState], settings: RouterSettings) -> None:
    while True:
        for service in services.values():
            try:
                await _sweep_service(service, settings)
            except Exception:
                logger.exception("reaper sweep failed for %s", service.config.name)
        await asyncio.sleep(settings.poll_interval_seconds)
