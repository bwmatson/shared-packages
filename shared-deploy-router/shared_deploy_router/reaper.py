"""Background sweep: for every draining backend, poll its own activity
probe and reap (stop+remove, via docker_client) only once it has reported
continuously idle for `drain_grace_seconds`. A stop that fails is retried every
sweep. A probe that errors, times out, or 500s counts as "busy" for that sweep
— never as idle — so a backend we can't currently ask is never assumed safe to
kill.
"""

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial

from shared.http import HTTPAsyncClient

from shared_deploy_router import docker_client
from shared_deploy_router.registry import Backend, ServiceState, stop_draining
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


async def _reap(service: ServiceState, backend: Backend, docker_api_base_url: str) -> None:
    async with service.lock:
        # While this waited for the lock the name may have been reaped, made
        # current again, or since demoted afresh (which clears idle_since).
        if not _is_draining(service, backend):
            return
        if backend.idle_since is None and not backend.stop_attempted:
            return
        stop = partial(docker_client.stop_and_remove, docker_api_base_url=docker_api_base_url)
        try:
            await stop_draining(service, backend, stop)
        except Exception:
            logger.exception("failed to reap %s — will retry next sweep", backend.name)
            return
        since = backend.idle_since or backend.draining_since
        idle_for = (datetime.now(UTC) - since).total_seconds()
        logger.info(
            "reaped %s for %s after %.0fs idle", backend.name, service.config.name, idle_for
        )


async def _idle_for_grace(
    service: ServiceState, backend: Backend, now: datetime, drain_grace_seconds: int
) -> bool:
    """Probes the backend, and says whether it has now been idle for the whole
    grace period."""
    idle = await _probe_idle(service, backend)
    if not _is_draining(service, backend):
        return False  # re-registered or removed during the probe
    if not idle:
        backend.idle_since = None
        return False
    if backend.idle_since is None:
        backend.idle_since = now
        return False
    return (now - backend.idle_since).total_seconds() >= drain_grace_seconds


async def _sweep_backend(
    service: ServiceState, backend: Backend, now: datetime, settings: RouterSettings
) -> None:
    # A stop already attempted is retried without a probe: a stopped container
    # does not answer one, which would read as busy for ever.
    if backend.stop_attempted or await _idle_for_grace(
        service, backend, now, settings.drain_grace_seconds
    ):
        await _reap(service, backend, settings.docker_api_base_url)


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
