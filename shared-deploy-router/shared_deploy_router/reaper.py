"""Background sweep: for every draining backend, poll its own activity
probe and reap (stop+remove, via docker_client) only once it has reported
continuously idle for `settings.drain_grace_seconds`. A probe that errors,
times out, or 500s counts as "busy" for that sweep — never as idle — so a
backend we can't currently ask is never assumed safe to kill.
"""

import asyncio
import logging
from datetime import UTC, datetime

from shared.http import HTTPAsyncClient

from shared_deploy_router import docker_client
from shared_deploy_router.registry import Backend, ServiceState, all_services
from shared_deploy_router.settings import settings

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


async def _sweep_service(service: ServiceState) -> None:
    now = datetime.now(UTC)
    for backend in list(service.draining.values()):
        idle = await _probe_idle(service, backend)
        if not idle:
            backend.idle_since = None
            continue
        if backend.idle_since is None:
            backend.idle_since = now
            continue

        elapsed = (now - backend.idle_since).total_seconds()
        if elapsed < settings.drain_grace_seconds:
            continue

        async with service.lock:
            if backend.name not in service.draining:
                continue  # reaped or cancel-drained concurrently
            try:
                await docker_client.stop_and_remove(backend.name)
            except Exception:
                logger.exception("failed to reap %s — will retry next sweep", backend.name)
                continue
            service.draining.pop(backend.name, None)
            logger.info(
                "reaped %s for %s after %.0fs idle", backend.name, service.config.name, elapsed
            )


async def run_forever() -> None:
    while True:
        for service in all_services().values():
            try:
                await _sweep_service(service)
            except Exception:
                logger.exception("reaper sweep failed for %s", service.config.name)
        await asyncio.sleep(settings.poll_interval_seconds)
