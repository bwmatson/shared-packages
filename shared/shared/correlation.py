"""A correlation ID carried through a request, its logs and its outbound
calls, so one value can be searched across services. Needs the `correlation` extra."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

HEADER_NAME = "X-Correlation-Id"

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def get_correlation_id() -> str | None:
    """The current request's ID, or None outside a request."""
    return _correlation_id.get()


def correlation_headers(
    headers: dict[str, str] | None = None,
    *,
    correlation_id: str | None = None,
) -> dict[str, str]:
    """`headers` plus the correlation ID: the one given, else the current
    one, else a new one."""
    result = dict(headers or {})
    result[HEADER_NAME] = correlation_id or get_correlation_id() or str(uuid.uuid4())
    return result


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Takes X-Correlation-Id from the request, or makes one, holds it for
    the request and echoes it on the response. Tasks created during the request
    keep it."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(HEADER_NAME) or str(uuid.uuid4())
        token = _correlation_id.set(incoming)
        try:
            response = await call_next(request)
        finally:
            _correlation_id.reset(token)
        response.headers[HEADER_NAME] = incoming
        return response


@contextmanager
def correlation_scope(correlation_id: str) -> Iterator[None]:
    """Set the ID for a block of work with no request behind it, such as a
    job resumed later."""
    token = _correlation_id.set(correlation_id)
    try:
        yield
    finally:
        _correlation_id.reset(token)
