"""Builds the public-facing reverse-proxy app for one protected service.
Every request — whatever the method/path — goes to `service.current`'s
backend; there is no per-request stickiness (see docs/plans: the one real
caller today, Hermes's a2a client, holds a single HTTP connection open for
an entire crawl rather than polling a specific backend by task id
afterward, so plain "new requests go to current, in-flight ones on a
draining backend finish where they started" is sufficient — see
src/registry.py for why a draining backend is never handed a *new*
request).

No auth of its own: whatever the real backend already enforces (or
doesn't) is preserved, since every header except the hop-by-hop ones is
forwarded through unchanged.
"""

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


def build_proxy_app(service: ServiceState, client: httpx2.AsyncClient) -> FastAPI:
    app = FastAPI(title=f"deploy-router proxy: {service.config.name}")

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    )
    async def proxy(full_path: str, request: Request) -> Response:
        backend = service.current
        if backend is None:
            return Response(
                content=f'{{"error":"no current backend registered for {service.config.name}"}}',
                status_code=503,
                media_type="application/json",
            )

        body = await request.body()

        async def _do_request() -> httpx2.Response:
            # Re-read service.current fresh on every attempt (not just the
            # `backend` captured once above) — a retry should land on a
            # newly-registered backend if one just took over mid-cutover,
            # not a second attempt against the one that just went away.
            current = service.current
            if current is None:
                raise httpx2.RequestError(
                    f"no current backend registered for {service.config.name}"
                )
            retry_url = current.base_url.rstrip("/") + "/" + full_path
            if request.url.query:
                retry_url += "?" + request.url.query
            req = client.build_request(
                request.method,
                retry_url,
                headers=_filtered_headers(request.headers.items()),
                content=body,
            )
            # stream=True: returns as soon as upstream's response headers
            # arrive, body not yet read — required for a2a's SubscribeToTask/
            # SendStreamingMessage (real SSE streams, held open for a whole
            # crawl) to actually relay live instead of hanging here until the
            # stream closes and delivering everything at once. Every existing
            # non-streaming caller (GetTask, ListTasks, SendMessage) sees
            # identical behavior either way — a body arriving in one chunk vs.
            # several is invisible to a plain fetch() caller.
            return await client.send(req, stream=True)

        try:
            if request.method in _IDEMPOTENT_METHODS:
                upstream = await retry_http_call()(_do_request)()
            else:
                upstream = await _do_request()
        except httpx2.RequestError as exc:
            return Response(
                content=(
                    f'{{"error":"backend {backend.name} for {service.config.name} '
                    f'unreachable: {exc}"}}'
                ),
                status_code=502,
                media_type="application/json",
            )

        # Branch on the upstream response's own Content-Type, not the
        # inbound request's Accept header: a2a doesn't content-negotiate —
        # SendStreamingMessage/SubscribeToTask always come back
        # text/event-stream and everything else (GetTask, ListTasks,
        # SendMessage, the agent-card fetch) always comes back a normal
        # buffered body, decided purely by which JSON-RPC method was
        # called. Checking the actual response type is what's true
        # regardless of what a given caller happened to send, and it keeps
        # every non-streaming caller on byte-identical behavior to before
        # this change (full buffer, retry covers the whole transfer) —
        # only a genuine SSE response takes the new incremental-relay path.
        content_type = upstream.headers.get("content-type", "")
        if not content_type.startswith("text/event-stream"):
            body = await upstream.aread()
            await upstream.aclose()
            return Response(
                content=body,
                status_code=upstream.status_code,
                headers=_filtered_headers(upstream.headers.items()),
                media_type=content_type or None,
            )

        # A real SSE stream (a2a's SubscribeToTask/SendStreamingMessage),
        # held open for as long as the underlying task keeps running.
        # Deliberate behavior change from the old buffered version, scoped
        # to only this path: a connect-phase failure (never got a response
        # at all) is still inside _do_request() above and so still gets
        # retried for idempotent methods; a failure partway through
        # relaying the body here is NOT retried — it just breaks the
        # stream the actual caller is reading. That's the only safe option
        # once bytes have already reached that caller (retrying would risk
        # duplicated/interleaved data); callers of a long-lived stream
        # (agui-backend's a2a task subscriptions) already treat a broken
        # stream as "resync on the next poll" rather than assuming this
        # proxy will paper over it.
        async def _relay_body():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(
            _relay_body(),
            status_code=upstream.status_code,
            headers=_filtered_headers(upstream.headers.items()),
            media_type=content_type,
        )

    return app
