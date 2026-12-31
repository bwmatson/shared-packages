"""The app factory a repository's main.py calls with its own services and
settings: one public proxy server per service, the admin API, and the reaper
loop, in one process.

Each service is a stable identity other services depend on by port, so it gets
its own listen port rather than path-based service selection — a backend's own
routing can't collide with how this router picks one.
"""

import asyncio
import logging
from collections.abc import Iterable

import httpx2
import uvicorn
from fastapi import FastAPI
from shared.logging_config import configure_logging

from shared_deploy_router import reaper
from shared_deploy_router.admin import build_admin_app
from shared_deploy_router.demotion import DemotionHook
from shared_deploy_router.proxy import build_proxy_app
from shared_deploy_router.registry import ServiceConfig, build_services
from shared_deploy_router.settings import RouterSettings

logger = logging.getLogger(__name__)


def _uvicorn_server(app: FastAPI, port: int, log_level: str) -> uvicorn.Server:
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level=log_level.lower())
    return uvicorn.Server(config)


async def serve(
    configs: Iterable[ServiceConfig],
    settings: RouterSettings,
    *,
    on_demoted: DemotionHook | None = None,
) -> None:
    services = build_services(configs)
    client = httpx2.AsyncClient(
        timeout=httpx2.Timeout(
            connect=10.0, read=settings.proxy_read_timeout_seconds, write=30.0, pool=10.0
        )
    )
    servers = [
        _uvicorn_server(
            build_proxy_app(service, client), service.config.proxy_port, settings.log_level
        )
        for service in services.values()
    ]
    admin_app = build_admin_app(services, settings, on_demoted=on_demoted)
    servers.append(_uvicorn_server(admin_app, settings.admin_port, settings.log_level))
    logger.info(
        "deploy-router up — %s admin:%d",
        " ".join(f"{s.config.name}:{s.config.proxy_port}" for s in services.values()),
        settings.admin_port,
    )
    try:
        await asyncio.gather(*(s.serve() for s in servers), reaper.run_forever(services, settings))
    finally:
        await client.aclose()


def run(
    configs: Iterable[ServiceConfig],
    settings: RouterSettings,
    *,
    on_demoted: DemotionHook | None = None,
) -> None:
    """Configures logging, then serves until the process is signalled: a
    signal ends the process, so this does not return."""
    configure_logging(settings.log_level)
    asyncio.run(serve(configs, settings, on_demoted=on_demoted))
