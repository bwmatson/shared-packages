"""Builds the public-facing reverse-proxy app for one protected service.
Every request — whatever the method/path — goes to `service.current`'s
backend; there is no per-request stickiness (a caller such as an A2A client
holds a single HTTP connection open for a whole job rather than polling a
specific backend by task id afterward, so plain "new requests go to current, in-flight ones on a
draining backend finish where they started" is sufficient — see
registry.py for why a draining backend is never handed a *new*
request).

No auth of its own: whatever the real backend already enforces (or
doesn't) is preserved, since every header except the hop-by-hop ones is
forwarded through unchanged.
"""

from collections.abc import AsyncIterator
from functools import partial

import httpx2
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse
from shared.http import retry_http_call

from shared_deploy_router.registry import ServiceState

# Only genuinely idempotent methods get retried on a connection failure — a
# RequestError here most often means the connection never reached the
# backend at all (refused/reset before any bytes went out, the realistic
# shape during a backend swap), but that's not provably true for every
# case (a request could time out after the backend already started
# processing it). Retrying a GET/HEAD/PUT/DELETE/OPTIONS that never lands
# is harmless; retrying a POST/PATCH that DID land risks a duplicate
# side-effecting call (e.g. a duplicate task submission through a2a) — so
# those two pass through unretried, exactly as today.
_IDEMPOTENT_METHODS = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}

_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


def _filtered_headers(items) -> dict:
    return {k: v for k, v in items if k.lower() not in _HOP_BY_HOP}


def _error(status_code: int, message: str) -> Response:
    return Response(
        content=f'{{"error":"{message}"}}',
        status_code=status_code,
        media_type="application/json",
    )


async def _send(
    service: ServiceState,
    client: httpx2.AsyncClient,
    request: Request,
    full_path: str,
    body: bytes,
) -> httpx2.Response:
    # Re-read service.current fresh on every attempt — a retry should land on a
    # newly-registered backend if one just took over mid-cutover, not a second
    # attempt against the one that just went away.
    current = service.current
    if current is None:
        raise httpx2.RequestError(f"no current backend registered for {service.config.name}")
    url = current.base_url.rstrip("/") + "/" + full_path
    if request.url.query:
        url += "?" + request.url.query
    upstream_request = client.build_request(
        request.method,
        url,
        headers=_filtered_headers(request.headers.items()),
        content=body,
    )
    # stream=True: returns as soon as upstream's response headers arrive, body
    # not yet read — required for real SSE streams (a2a's SubscribeToTask/
    # SendStreamingMessage, held open for a whole crawl) to relay live instead
    # of hanging here until the stream closes and delivering everything at
    # once. A non-streaming caller sees identical behavior either way.
    return await client.send(upstream_request, stream=True)


async def _buffered(upstream: httpx2.Response, content_type: str) -> Response:
    body = await upstream.aread()
    await upstream.aclose()
    return Response(
        content=body,
        status_code=upstream.status_code,
        headers=_filtered_headers(upstream.headers.items()),
        media_type=content_type or None,
    )


# A real SSE stream, held open for as long as the underlying task keeps
# running. A connect-phase failure (never got a response at all) happens in
# _send() and so is still retried for idempotent methods; a failure partway
# through relaying the body here is NOT retried — it just breaks the stream the
# caller is reading. That's the only safe option once bytes have already
# reached that caller (retrying would risk duplicated/interleaved data);
# callers of a long-lived stream treat a broken one as "resync on the next
# poll" rather than assuming this proxy will paper over it.
async def _relay_body(upstream: httpx2.Response) -> AsyncIterator[bytes]:
    try:
        async for chunk in upstream.aiter_raw():
            yield chunk
    finally:
        await upstream.aclose()


async def _proxy(
    service: ServiceState, client: httpx2.AsyncClient, full_path: str, request: Request
) -> Response:
    backend = service.current
    if backend is None:
        return _error(503, f"no current backend registered for {service.config.name}")

    send = partial(_send, service, client, request, full_path, await request.body())
    try:
        if request.method in _IDEMPOTENT_METHODS:
            upstream = await retry_http_call()(send)()
        else:
            upstream = await send()
    except httpx2.RequestError as exc:
        return _error(502, f"backend {backend.name} for {service.config.name} unreachable: {exc}")

    # Branch on the upstream response's own Content-Type, not the inbound
    # request's Accept header: a2a doesn't content-negotiate — the JSON-RPC
    # method alone decides between an SSE stream and a buffered body. Only a
    # genuine SSE response takes the incremental-relay path; everything else is
    # buffered whole.
    content_type = upstream.headers.get("content-type", "")
    if not content_type.startswith("text/event-stream"):
        return await _buffered(upstream, content_type)
    return StreamingResponse(
        _relay_body(upstream),
        status_code=upstream.status_code,
        headers=_filtered_headers(upstream.headers.items()),
        media_type=content_type,
    )


def build_proxy_app(service: ServiceState, client: httpx2.AsyncClient) -> FastAPI:
    app = FastAPI(title=f"deploy-router proxy: {service.config.name}")

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    )
    async def proxy(full_path: str, request: Request) -> Response:
        return await _proxy(service, client, full_path, request)

    return app
