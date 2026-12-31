import uuid

import httpx2
import pytest
from shared.correlation import HEADER_NAME, correlation_scope
from shared.http import HTTPAsyncClient, retry_http_call


def _echo_transport() -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"received": request.headers.get(HEADER_NAME)})

    return httpx2.MockTransport(handler)


@pytest.mark.asyncio
async def test_auto_injects_header_with_no_explicit_call():
    async with HTTPAsyncClient(transport=_echo_transport()) as client:
        resp = await client.get("https://example.test/x")
    uuid.UUID(resp.json()["received"])


@pytest.mark.asyncio
async def test_uses_ambient_correlation_scope():
    async with HTTPAsyncClient(transport=_echo_transport()) as client:
        with correlation_scope("scoped-id"):
            resp = await client.post("https://example.test/x", json={})
    assert resp.json()["received"] == "scoped-id"


@pytest.mark.asyncio
async def test_setdefault_does_not_override_explicit_header():
    async with HTTPAsyncClient(transport=_echo_transport()) as client:
        with correlation_scope("ambient-id"):
            resp = await client.get(
                "https://example.test/x", headers={HEADER_NAME: "explicit-wins"}
            )
    assert resp.json()["received"] == "explicit-wins"


@pytest.mark.asyncio
async def test_retry_http_call_recovers_from_transient_connect_error():
    attempts = 0

    @retry_http_call(max_retry_seconds=5.0, min_wait_seconds=0.01, max_wait_seconds=0.02)
    async def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx2.ConnectError("boom", request=httpx2.Request("GET", "https://example.test"))
        return "ok"

    assert await flaky() == "ok"
    assert attempts == 3


@pytest.mark.asyncio
async def test_retry_http_call_does_not_retry_4xx():
    attempts = 0

    @retry_http_call(max_retry_seconds=5.0, min_wait_seconds=0.01, max_wait_seconds=0.02)
    async def always_404() -> None:
        nonlocal attempts
        attempts += 1
        request = httpx2.Request("GET", "https://example.test")
        response = httpx2.Response(404, request=request)
        raise httpx2.HTTPStatusError("not found", request=request, response=response)

    with pytest.raises(httpx2.HTTPStatusError):
        await always_404()
    assert attempts == 1


@pytest.mark.asyncio
async def test_retry_http_call_reraises_original_exception_after_budget_exhausted():
    @retry_http_call(max_retry_seconds=0.05, min_wait_seconds=0.01, max_wait_seconds=0.02)
    async def always_fails() -> None:
        raise httpx2.ConnectError("boom", request=httpx2.Request("GET", "https://example.test"))

    with pytest.raises(httpx2.ConnectError):
        await always_fails()


@pytest.mark.asyncio
async def test_retry_http_call_says_that_it_gave_up(caplog: pytest.LogCaptureFixture):
    @retry_http_call(max_retry_seconds=0)
    async def always_fails() -> None:
        raise httpx2.ConnectError("boom")

    with pytest.raises(httpx2.ConnectError):
        await always_fails()

    [record] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert record.name == "shared.http"
    assert record.getMessage().startswith("HTTP call still failing after 1 attempt(s) over ")
