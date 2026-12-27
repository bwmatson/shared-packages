"""Shared-secret HTTP auth: one static API key per service, compared with
hmac.compare_digest, 401 if it doesn't match or no key is configured.
Use `Depends(require_api_key)`, or `require_api_key_with(...)` for another header."""

import hmac
from collections.abc import Callable

from fastapi import HTTPException, Request

from .settings import settings

__all__ = ["check_api_key", "require_api_key", "require_api_key_with"]


def check_api_key(headers, *, header_name: str = "X-Api-Key") -> bool:
    if not settings.api_key:
        return False
    presented = headers.get(header_name, "")
    return hmac.compare_digest(presented, settings.api_key)


def require_api_key(request: Request) -> None:
    if not check_api_key(request.headers):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def require_api_key_with(
    header_name: str, *, detail: str = "Invalid or missing API key"
) -> Callable[[Request], None]:
    """For a route that takes the key in a header other than X-Api-Key."""

    def _dependency(request: Request) -> None:
        if not check_api_key(request.headers, header_name=header_name):
            raise HTTPException(status_code=401, detail=detail)

    return _dependency
