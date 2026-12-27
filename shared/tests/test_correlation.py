import uuid

from shared.correlation import (
    HEADER_NAME,
    CorrelationIdMiddleware,
    correlation_headers,
    correlation_scope,
    get_correlation_id,
)
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient


def _build_app() -> Starlette:
    async def echo(request):
        return PlainTextResponse(correlation_headers()[HEADER_NAME])

    app = Starlette(routes=[Route("/", echo)])
    app.add_middleware(CorrelationIdMiddleware)
    return app


def test_middleware_reuses_supplied_header():
    client = TestClient(_build_app())
    resp = client.get("/", headers={HEADER_NAME: "caller-supplied-id"})
    assert resp.status_code == 200
    assert resp.text == "caller-supplied-id"
    assert resp.headers[HEADER_NAME] == "caller-supplied-id"


def test_middleware_generates_id_when_absent():
    client = TestClient(_build_app())
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.text == resp.headers[HEADER_NAME]
    uuid.UUID(resp.text)


def test_middleware_generates_distinct_ids_per_request():
    client = TestClient(_build_app())
    first = client.get("/").text
    second = client.get("/").text
    assert first != second


def test_correlation_headers_explicit_override_wins():
    headers = correlation_headers({"X-Api-Key": "k"}, correlation_id="explicit-id")
    assert headers == {"X-Api-Key": "k", HEADER_NAME: "explicit-id"}


def test_correlation_headers_falls_back_to_fresh_uuid_outside_any_request():
    headers = correlation_headers()
    uuid.UUID(headers[HEADER_NAME])


def test_correlation_headers_preserves_existing_headers():
    headers = correlation_headers({"Content-Type": "application/json"}, correlation_id="x")
    assert headers["Content-Type"] == "application/json"
    assert headers[HEADER_NAME] == "x"


def test_correlation_scope_seeds_ambient_value_for_its_block():
    assert get_correlation_id() is None
    with correlation_scope("resumed-task-id"):
        assert get_correlation_id() == "resumed-task-id"
        assert correlation_headers()[HEADER_NAME] == "resumed-task-id"
    assert get_correlation_id() is None


def test_correlation_scope_nesting_restores_outer_value():
    with correlation_scope("outer"):
        with correlation_scope("inner"):
            assert get_correlation_id() == "inner"
        assert get_correlation_id() == "outer"
