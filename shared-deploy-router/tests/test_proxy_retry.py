"""Coverage for src/proxy.py's retry behavior — the fix for deploy-router's
own proxy having zero retry protection despite being the one component
whose whole job is making a backend swap transparent to callers. Confirms
the two things that matter: a GET recovers from one transient connection
failure, and a POST does NOT retry at all (today's behavior, deliberately
preserved to avoid ever risking a duplicate side-effecting call).
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import mock

import httpx2
import pytest
from shared_deploy_router.proxy import build_proxy_app
from shared_deploy_router.registry import Backend, ServiceConfig, ServiceState


def _fake_client(send_side_effect) -> SimpleNamespace:
    """A stand-in for httpx2.AsyncClient exposing just the two methods
    src/proxy.py actually calls: build_request() (sync, constructs the
    Request) and send() (async, the one that can raise/retry). Mocking a
    single .request() call here would miss that proxy.py builds the
    request separately so it can pass stream=True to send() — see that
    module's own comment on why (SSE relay for a2a's streaming methods)."""
    return SimpleNamespace(
        build_request=lambda method, url, *, headers=None, content=None: httpx2.Request(
            method, url, headers=headers, content=content
        ),
        send=mock.AsyncMock(side_effect=send_side_effect),
    )


def _service_with_backend(base_url: str) -> ServiceState:
    config = ServiceConfig(
        name="a2a", proxy_port=9901, activity_path="/internal/activity", is_idle=lambda _: False
    )
    service = ServiceState(config=config)
    service.current = Backend(
        name="a2a-app-test",
        base_url=base_url,
        activity_url=f"{base_url}/internal/activity",
        role="current",
        registered_at=datetime.now(UTC),
    )
    return service


@pytest.mark.asyncio
async def test_get_retries_and_succeeds_after_one_transient_failure():
    service = _service_with_backend("http://backend/")
    real_response = httpx2.Response(200, content=b"ok")
    fake_client = _fake_client([httpx2.ConnectError("refused"), real_response])
    app = build_proxy_app(service, fake_client)

    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as test_client:
        resp = await test_client.get("/some/path")

    assert resp.status_code == 200
    assert resp.content == b"ok"
    assert fake_client.send.await_count == 2


@pytest.mark.asyncio
async def test_post_does_not_retry_on_connection_failure():
    """The deliberate carve-out: a POST that fails to connect must NOT be
    retried, even though the exact same failure on a GET would be — see
    proxy.py's own _IDEMPOTENT_METHODS comment for why (avoiding any
    chance of a duplicate side-effecting call reaching a backend that
    actually received the first attempt)."""
    service = _service_with_backend("http://backend/")
    fake_client = _fake_client(httpx2.ConnectError("refused"))
    app = build_proxy_app(service, fake_client)

    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as test_client:
        resp = await test_client.post("/some/path", json={"x": 1})

    assert resp.status_code == 502
    fake_client.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_lands_on_newly_promoted_backend():
    """A retry must re-read service.current fresh, not retry against the
    same backend reference captured at the top of the request — otherwise
    a backend swap mid-retry would still fail instead of transparently
    succeeding against the new one."""
    service = _service_with_backend("http://old-backend/")
    seen_urls: list[str] = []

    def _build_request(method, url, *, headers=None, content=None):
        seen_urls.append(url)
        if len(seen_urls) == 1:
            # Simulate the old backend disappearing mid-request, and a new
            # one being promoted before the retry fires.
            service.current = Backend(
                name="a2a-app-new",
                base_url="http://new-backend/",
                activity_url="http://new-backend/internal/activity",
                role="current",
                registered_at=datetime.now(UTC),
            )
        return httpx2.Request(method, url, headers=headers, content=content)

    async def _send(request, **kwargs):
        if len(seen_urls) == 1:
            raise httpx2.ConnectError("refused")
        return httpx2.Response(200, content=b"ok")

    fake_client = SimpleNamespace(
        build_request=_build_request, send=mock.AsyncMock(side_effect=_send)
    )
    app = build_proxy_app(service, fake_client)

    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as test_client:
        resp = await test_client.get("/some/path")

    assert resp.status_code == 200
    assert seen_urls[0].startswith("http://old-backend/")
    assert seen_urls[1].startswith("http://new-backend/")
