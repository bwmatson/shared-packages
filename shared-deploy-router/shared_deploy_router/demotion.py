"""The hook a repository plugs in to hear that a backend was demoted to
draining — to ask it to hand its work over, for instance. It is told after the
registry has changed, off the request's path: the admin API's response does not
wait for it, and its failure changes nothing."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from shared_deploy_router.registry import Backend

logger = logging.getLogger("deploy_router.admin")


class DemotionCause(StrEnum):
    REGISTERED = "registered"  # a newly registered backend took over
    CANCEL_DRAIN = "cancel_drain"  # a bad deploy was aborted


class Demotion(BaseModel):
    model_config = ConfigDict(frozen=True)

    service_name: str
    demoted: Backend  # now draining
    current: Backend  # what replaced it
    cause: DemotionCause


DemotionHook = Callable[[Demotion], Awaitable[None]]

# The event loop holds tasks weakly; this keeps them until they finish.
_running: set[asyncio.Task] = set()


async def _call(hook: DemotionHook, demotion: Demotion) -> None:
    try:
        await hook(demotion)
    except Exception:
        logger.warning(
            "demotion hook failed for %s backend %s",
            demotion.service_name,
            demotion.demoted.name,
            exc_info=True,
        )


def notify(hook: DemotionHook, demotion: Demotion) -> None:
    task = asyncio.create_task(_call(hook, demotion))
    _running.add(task)
    task.add_done_callback(_running.discard)
