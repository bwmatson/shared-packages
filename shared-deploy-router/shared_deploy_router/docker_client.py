"""Talks to the docker-socket-proxy sidecar (tecnativa/docker-socket-proxy,
see docker-compose.yml) rather than /var/run/docker.sock directly — that
sidecar is configured to allow only container list/stop/delete, nothing
else (no exec, no image/volume/network mutation), so this router never
holds raw Docker-Engine-equivalent-root access even though it does end up
deciding when a container dies.

Plain Docker Engine API calls, unversioned (dockerd defaults to its
newest supported version when no /v1.NN/ prefix is given) — the proxy is a
transparent filter in front of the same API, not a different one.
"""

import logging

import httpx2

from shared_deploy_router.settings import settings

logger = logging.getLogger(__name__)


async def stop_and_remove(container_name: str) -> None:
    async with httpx2.AsyncClient(base_url=settings.docker_api_base_url, timeout=30.0) as client:
        stop_resp = await client.post(f"/containers/{container_name}/stop")
        # 304 = already stopped, 404 = already gone — both fine to proceed past.
        if stop_resp.status_code not in (204, 304, 404):
            stop_resp.raise_for_status()

        remove_resp = await client.delete(f"/containers/{container_name}")
        if remove_resp.status_code == 404:
            logger.info("reap: %s already removed", container_name)
            return
        remove_resp.raise_for_status()
        logger.info("reap: stopped and removed %s", container_name)
