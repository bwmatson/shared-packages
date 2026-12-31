"""In-memory backend registry, one per protected service.

Each service has at most one `current` backend (gets every new proxied
request) and zero or more `draining` backends (kept reachable for whatever
request is already in flight against them, never handed a new one, and
polled by reaper.py until their own activity probe reports idle for
`drain_grace_seconds`).

Deliberately in-process and non-persisted: a router restart loses draining-backend bookkeeping, but
that only means an already-idle-eligible old container waits to be reaped
until an operator re-registers or force-reaps it; it does not risk killing
something active, since idle_since always starts fresh (never assumed).
"""

import asyncio
from collections.abc import Callable, Iterable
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
    # Extra headers the reaper sends with every activity-probe GET against
    # this service's backends, for a backend that gates that route. Empty for
    # one whose activity route has no auth.
    activity_headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ServiceState:
    config: ServiceConfig
    current: Backend | None = None
    draining: dict[str, Backend] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def activity_url_for(self, base_url: str) -> str:
        return base_url.rstrip("/") + self.config.activity_path


def build_services(configs: Iterable[ServiceConfig]) -> dict[str, ServiceState]:
    """A fresh registry, with no backends yet, keyed by service name."""
    return {config.name: ServiceState(config=config) for config in configs}


def _demote_current(service: ServiceState, now: datetime) -> Backend | None:
    """Moves the current backend, if any, to draining and returns it. The
    caller holds service.lock and sets the new current."""
    old = service.current
    if old is not None:
        old.role = "draining"
        old.draining_since = now
        old.idle_since = None
        service.draining[old.name] = old
    return old


def _update_current(service: ServiceState, base_url: str) -> Backend:
    current = service.current
    current.base_url = base_url
    current.activity_url = service.activity_url_for(base_url)
    return current


async def promote(
    service: ServiceState, name: str, base_url: str
) -> tuple[Backend, Backend | None]:
    """Registers `name`/`base_url` as the new current backend for `service`,
    and returns it with the backend it demoted, if any. A demoted backend is
    never dropped outright — see reaper.py for how it goes away.

    A name is in the registry once. Registering the current name again (a
    retry, or a new URL) updates that backend and demotes nothing; registering
    a draining name takes it out of draining and makes it current."""
    async with service.lock:
        if service.current is not None and service.current.name == name:
            return _update_current(service, base_url), None
        now = datetime.now(UTC)
        service.draining.pop(name, None)
        demoted = _demote_current(service, now)
        service.current = Backend(
            name=name,
            base_url=base_url,
            activity_url=service.activity_url_for(base_url),
            role="current",
            registered_at=now,
        )
        return service.current, demoted


async def cancel_drain(service: ServiceState, name: str) -> tuple[Backend, Backend | None]:
    """Promotes a draining backend back to current — the abort path for a bad
    deploy — and returns it with the backend that becomes draining instead.
    Raises KeyError if `name` is not draining."""
    async with service.lock:
        backend = service.draining.pop(name, None)
        if backend is None:
            raise KeyError(name)
        demoted = _demote_current(service, datetime.now(UTC))
        backend.role = "current"
        backend.draining_since = None
        backend.idle_since = None
        service.current = backend
        return backend, demoted
