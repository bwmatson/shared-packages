"""Admin API — the deploy script's target, plus manual
operator use (status checks, aborting a bad deploy, forcing an immediate
reap). Every route requires X-Api-Key (shared.auth); this is the only
authenticated surface in this service — the public proxy routes
(proxy.py) carry no auth of their own.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from shared.auth import require_api_key

from shared_deploy_router import docker_client
from shared_deploy_router.demotion import Demotion, DemotionCause, DemotionHook, notify
from shared_deploy_router.registry import (
    Backend,
    BackendStopping,
    ServiceState,
    cancel_drain,
    promote,
    stop_draining,
)
from shared_deploy_router.settings import RouterSettings

router = APIRouter(prefix="/admin", dependencies=[Depends(require_api_key)])


class RegisterBackend(BaseModel):
    name: str
    base_url: str


class _AdminContext(BaseModel):
    """What one admin app's routes work on."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    services: Mapping[str, ServiceState]
    settings: RouterSettings
    on_demoted: DemotionHook | None

    def service(self, name: str) -> ServiceState:
        # Called by the handlers, not a dependency: a dependency's 404 would
        # come before the body's 422.
        service = self.services.get(name)
        if service is None:
            raise HTTPException(status_code=404, detail=f"unknown service {name!r}")
        return service

    def demoted(
        self, service_name: str, old: Backend | None, new: Backend, cause: DemotionCause
    ) -> None:
        if old is None or self.on_demoted is None:
            return
        notify(
            self.on_demoted,
            Demotion(service_name=service_name, demoted=old, current=new, cause=cause),
        )


def _context_of(request: Request) -> _AdminContext:
    return request.app.state.admin


Context = Annotated[_AdminContext, Depends(_context_of)]


def _backend_status(backend: Backend, now: datetime, drain_grace_seconds: int) -> dict:
    idle_for = (now - backend.idle_since).total_seconds() if backend.idle_since else None
    grace_remaining = max(0.0, drain_grace_seconds - idle_for) if idle_for is not None else None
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


def _service_status(service: ServiceState, now: datetime, drain_grace_seconds: int) -> dict:
    current = service.current
    return {
        "current": _backend_status(current, now, drain_grace_seconds) if current else None,
        "draining": [
            _backend_status(b, now, drain_grace_seconds) for b in service.draining.values()
        ],
    }


@router.get("/services")
async def list_services(context: Context) -> dict:
    now = datetime.now(UTC)
    grace = context.settings.drain_grace_seconds
    return {name: _service_status(s, now, grace) for name, s in context.services.items()}


@router.get("/{service_name}/status")
async def service_status(service_name: str, context: Context) -> dict:
    service = context.service(service_name)
    return _service_status(service, datetime.now(UTC), context.settings.drain_grace_seconds)


@router.post("/{service_name}/backends")
async def register_backend(service_name: str, body: RegisterBackend, context: Context) -> dict:
    """Registers a freshly-started container as the new `current` backend
    for `service_name`. Whatever was current before (if anything) moves to
    draining — see registry.py's promote()."""
    service = context.service(service_name)
    try:
        backend, old = await promote(service, body.name, body.base_url)
    except BackendStopping as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    context.demoted(service_name, old, backend, DemotionCause.REGISTERED)
    return _backend_status(backend, datetime.now(UTC), context.settings.drain_grace_seconds)


@router.post("/{service_name}/backends/{backend_name}/cancel-drain")
async def cancel_drain_backend(service_name: str, backend_name: str, context: Context) -> dict:
    """Aborts a bad deploy: re-promotes a draining backend back to
    current. Whatever is current now goes back to draining in its place."""
    service = context.service(service_name)
    try:
        backend, old = await cancel_drain(service, backend_name)
    except BackendStopping as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"{backend_name!r} is not a draining backend of {service_name!r}",
        ) from None
    context.demoted(service_name, old, backend, DemotionCause.CANCEL_DRAIN)
    return _backend_status(backend, datetime.now(UTC), context.settings.drain_grace_seconds)


@router.post("/{service_name}/backends/{backend_name}/reap-now")
async def reap_now(service_name: str, backend_name: str, context: Context) -> dict:
    """Forces an immediate stop+remove regardless of idle state — an
    explicit operator override, not something the reaper loop ever calls
    itself. Use only when you're certain nothing on that backend matters."""
    service = context.service(service_name)
    async with service.lock:
        if backend_name not in service.draining:
            raise HTTPException(
                status_code=404,
                detail=f"{backend_name!r} is not a draining backend of {service_name!r}",
            )
        stop = partial(
            docker_client.stop_and_remove,
            docker_api_base_url=context.settings.docker_api_base_url,
        )
        await stop_draining(service, service.draining[backend_name], stop)
    return {"reaped": backend_name}


def build_admin_app(
    services: Mapping[str, ServiceState],
    settings: RouterSettings,
    *,
    on_demoted: DemotionHook | None = None,
) -> FastAPI:
    app = FastAPI(title="deploy-router admin")
    app.state.admin = _AdminContext(services=services, settings=settings, on_demoted=on_demoted)
    app.include_router(router)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return app
