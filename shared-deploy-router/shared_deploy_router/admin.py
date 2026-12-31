"""Admin API — scripts/deploy-blue-green.sh's target, plus manual
operator use (status checks, aborting a bad deploy, forcing an immediate
reap). Every route requires X-Api-Key (shared.auth); this is the only
authenticated surface in this service — the public proxy routes
(src/proxy.py) carry no auth of their own.
"""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel
from shared.auth import require_api_key

from shared_deploy_router import docker_client
from shared_deploy_router.registry import Backend, all_services, cancel_drain, get_service, promote
from shared_deploy_router.settings import settings

logger = logging.getLogger("deploy_router.admin")

router = APIRouter(prefix="/admin", dependencies=[Depends(require_api_key)])


class RegisterBackend(BaseModel):
    name: str
    base_url: str


def _backend_status(backend: Backend, now: datetime) -> dict:
    idle_for = (now - backend.idle_since).total_seconds() if backend.idle_since else None
    grace_remaining = (
        max(0.0, settings.drain_grace_seconds - idle_for) if idle_for is not None else None
    )
    return {
        "name": backend.name,
        "base_url": backend.base_url,
        "role": backend.role,
        "registered_at": backend.registered_at.isoformat(),
        "draining_since": backend.draining_since.isoformat() if backend.draining_since else None,
        "idle_since": backend.idle_since.isoformat() if backend.idle_since else None,
        "seconds_idle": idle_for,
        "grace_remaining_seconds": grace_remaining,
    }


@router.get("/services")
async def list_services() -> dict:
    now = datetime.now(UTC)
    return {
        name: {
            "current": _backend_status(s.current, now) if s.current else None,
            "draining": [_backend_status(b, now) for b in s.draining.values()],
        }
        for name, s in all_services().items()
    }


@router.get("/{service_name}/status")
async def service_status(service_name: str) -> dict:
    service = get_service(service_name)
    if service is None:
        raise HTTPException(status_code=404, detail=f"unknown service {service_name!r}")
    now = datetime.now(UTC)
    return {
        "current": _backend_status(service.current, now) if service.current else None,
        "draining": [_backend_status(b, now) for b in service.draining.values()],
    }


@router.post("/{service_name}/backends")
async def register_backend(service_name: str, body: RegisterBackend) -> dict:
    """Registers a freshly-started container as the new `current` backend
    for `service_name`. Whatever was current before (if anything) moves to
    draining — see src/registry.py's promote()."""
    service = get_service(service_name)
    if service is None:
        raise HTTPException(status_code=404, detail=f"unknown service {service_name!r}")
    # No drain-handoff notification here, unlike ~/hermes' a2a copy of this
    # router: LightRAG has no mid-extraction handoff endpoint to cooperate
    # with, so the old backend just finishes its in-flight documents.
    backend = await promote(service, body.name, body.base_url)
    return _backend_status(backend, datetime.now(UTC))


@router.post("/{service_name}/backends/{backend_name}/cancel-drain")
async def cancel_drain_backend(service_name: str, backend_name: str) -> dict:
    """Aborts a bad deploy: re-promotes a draining backend back to
    current. Whatever is current now goes back to draining in its place."""
    service = get_service(service_name)
    if service is None:
        raise HTTPException(status_code=404, detail=f"unknown service {service_name!r}")
    try:
        backend = await cancel_drain(service, backend_name)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"{backend_name!r} is not a draining backend of {service_name!r}",
        ) from None
    return _backend_status(backend, datetime.now(UTC))


@router.post("/{service_name}/backends/{backend_name}/reap-now")
async def reap_now(service_name: str, backend_name: str) -> dict:
    """Forces an immediate stop+remove regardless of idle state — an
    explicit operator override, not something the reaper loop ever calls
    itself. Use only when you're certain nothing on that backend matters."""
    service = get_service(service_name)
    if service is None:
        raise HTTPException(status_code=404, detail=f"unknown service {service_name!r}")
    async with service.lock:
        if backend_name not in service.draining:
            raise HTTPException(
                status_code=404,
                detail=f"{backend_name!r} is not a draining backend of {service_name!r}",
            )
        await docker_client.stop_and_remove(backend_name)
        service.draining.pop(backend_name, None)
    return {"reaped": backend_name}


def build_admin_app() -> FastAPI:
    app = FastAPI(title="deploy-router admin")
    app.include_router(router)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return app
