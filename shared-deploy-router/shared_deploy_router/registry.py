"""In-memory backend registry, one per protected service — kg-svc only in
this repo (~/hermes runs its own copy of this router for a2a).

Each service has at most one `current` backend (gets every new proxied
request) and zero or more `draining` backends (kept reachable for whatever
request is already in flight against them, never handed a new one, and
polled by src/reaper.py until their own activity probe reports idle for
`settings.drain_grace_seconds`).

Deliberately in-process/non-persisted, matching this repo's existing
convention for exactly this kind of state (a2a's own job_state.py is
in-memory too) — a router restart loses draining-backend bookkeeping, but
that only means an already-idle-eligible old container waits to be reaped
until an operator re-registers or force-reaps it; it does not risk killing
something active, since idle_since always starts fresh (never assumed).
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import BaseModel


class Backend(BaseModel):
    name: str
    base_url: str
    activity_url: str
    role: str  # "current" | "draining"
    registered_at: datetime
    draining_since: datetime | None = None
    # First time the activity probe reported idle, *since it last went
    # draining* — reset to None the moment a probe reports busy again, so a
    # backend that goes quiet, then picks up trailing work, then goes quiet
    # again always gets the full grace period counted from its latest idle
    # streak, never an earlier one.
    idle_since: datetime | None = None


@dataclass
class ServiceConfig:
    name: str
    proxy_port: int
    activity_path: str
    # Given the parsed JSON body of a GET <backend>/<activity_path>, return
    # whether the backend is currently idle. Deliberately conservative at
    # call sites (see reaper.py): any probe error/timeout is treated as
    # "not idle", never as a truthy default from this function.
    is_idle: Callable[[dict], bool]
    # Extra headers the reaper must send with every activity-probe GET
    # against this service's backends — kg-svc's X-API-Key, since LightRAG
    # gates its whole HTTP surface behind it when set. Empty for a service
    # whose activity route has no auth.
    activity_headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ServiceState:
    config: ServiceConfig
    current: Backend | None = None
    draining: dict[str, Backend] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def activity_url_for(self, base_url: str) -> str:
        return base_url.rstrip("/") + self.config.activity_path


def _kg_svc_is_idle(body: dict) -> bool:
    # LightRAG's own GET /documents/pipeline_status — "busy" is its
    # existing field, no code change on kg-svc's side needed.
    return body.get("busy", True) is False


SERVICES: dict[str, ServiceState] = {}


def _build_services() -> dict[str, ServiceState]:
    from shared_deploy_router.settings import settings

    kg_svc_activity_headers = (
        {"X-API-Key": settings.lightrag_api_key} if settings.lightrag_api_key else {}
    )

    return {
        "kg-svc": ServiceState(
            config=ServiceConfig(
                name="kg-svc",
                proxy_port=settings.kg_svc_proxy_port,
                activity_path="/documents/pipeline_status",
                is_idle=_kg_svc_is_idle,
                activity_headers=kg_svc_activity_headers,
            )
        ),
    }


def get_service(name: str) -> ServiceState | None:
    if not SERVICES:
        SERVICES.update(_build_services())
    return SERVICES.get(name)


def all_services() -> dict[str, ServiceState]:
    if not SERVICES:
        SERVICES.update(_build_services())
    return SERVICES


async def promote(service: ServiceState, name: str, base_url: str) -> Backend:
    """Registers `name`/`base_url` as the new current backend for
    `service`. If a current backend already exists, it moves to draining
    (never dropped outright — see reaper.py for how it actually goes
    away). Re-promoting an already-draining backend (see cancel_drain in
    src/admin.py) is a separate operation, not this one."""
    async with service.lock:
        now = datetime.now(UTC)
        if service.current is not None:
            old = service.current
            old.role = "draining"
            old.draining_since = now
            old.idle_since = None
            service.draining[old.name] = old
        backend = Backend(
            name=name,
            base_url=base_url,
            activity_url=service.activity_url_for(base_url),
            role="current",
            registered_at=now,
        )
        service.current = backend
        return backend


async def cancel_drain(service: ServiceState, name: str) -> Backend:
    """Promotes a currently-draining backend back to current — the abort
    path for a bad deploy. Whatever is current now (the backend that was
    about to replace it) becomes draining instead, exactly like a normal
    promote."""
    async with service.lock:
        backend = service.draining.pop(name, None)
        if backend is None:
            raise KeyError(name)
        now = datetime.now(UTC)
        if service.current is not None:
            old = service.current
            old.role = "draining"
            old.draining_since = now
            old.idle_since = None
            service.draining[old.name] = old
        backend.role = "current"
        backend.draining_since = None
        backend.idle_since = None
        service.current = backend
        return backend
