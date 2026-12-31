"""In-memory backend registry, one per protected service.

Each service has at most one `current` backend (gets every new proxied
request) and zero or more `draining` backends (kept reachable for whatever
request is already in flight against them, never handed a new one, and
polled by reaper.py until their own activity probe reports idle for
`drain_grace_seconds`).

Deliberately in-process and non-persisted: a router restart loses
draining-backend bookkeeping, but that only means an already-idle-eligible old
container waits to be reaped until an operator re-registers or force-reaps it;
it does not risk killing something active, since idle_since always starts
fresh (never assumed).
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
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
    # Set before the first call to stop the container, and never cleared: the
    # call may take effect even if it raises.
    stop_attempted: bool = False


class BackendStopping(Exception):
    """The name cannot be made current: its container has been told to stop."""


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
    # Finished stop attempts per name, so that a registration can tell that one
    # happened while it waited for the lock.
    stops: Counter[str] = field(default_factory=Counter)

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


async def stop_draining(
    service: ServiceState, backend: Backend, stop: Callable[[str], Awaitable[None]]
) -> None:
    """Stops a draining backend's container and forgets it. The caller holds
    service.lock. If `stop` raises, the backend stays draining, marked."""
    backend.stop_attempted = True
    try:
        await stop(backend.name)
    finally:
        service.stops[backend.name] += 1
    service.draining.pop(backend.name, None)


def _refuse_if_stopping(service: ServiceState, name: str, stops_before: int) -> None:
    draining = service.draining.get(name)
    if service.stops[name] != stops_before or (draining and draining.stop_attempted):
        raise BackendStopping(
            f"{name!r} is being stopped and cannot be made current; register a new container"
        )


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
    a draining name takes it out of draining and makes it current. Raises
    BackendStopping if the name's stop has been attempted."""
    stops_before = service.stops[name]  # read before waiting for the lock
    async with service.lock:
        _refuse_if_stopping(service, name, stops_before)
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
    Raises KeyError if `name` is not draining, BackendStopping if its stop has
    been attempted."""
    async with service.lock:
        if name not in service.draining:
            raise KeyError(name)
        _refuse_if_stopping(service, name, service.stops[name])
        backend = service.draining.pop(name)
        demoted = _demote_current(service, datetime.now(UTC))
        backend.role = "current"
        backend.draining_since = None
        backend.idle_since = None
        service.current = backend
        return backend, demoted
