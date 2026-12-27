import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from shared.auth import check_api_key, require_api_key, require_api_key_with
from shared.auth.settings import settings


def test_check_api_key_fails_closed_when_no_key_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "")
    assert check_api_key({"X-Api-Key": "anything"}) is False


def test_check_api_key_false_when_header_missing(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret")
    assert check_api_key({}) is False


def test_check_api_key_false_when_header_mismatched(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret")
    assert check_api_key({"X-Api-Key": "wrong"}) is False


def test_check_api_key_true_when_header_matches(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret")
    assert check_api_key({"X-Api-Key": "secret"}) is True


def test_check_api_key_with_custom_header_name(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret")
    headers = {"X-Webhook-Token": "secret"}
    assert check_api_key(headers, header_name="X-Webhook-Token") is True
    assert check_api_key(headers, header_name="X-Api-Key") is False


@pytest.fixture
def app():
    app = FastAPI()

    @app.get("/default", dependencies=[Depends(require_api_key)])
    def default_route():
        return {"ok": True}

    @app.get(
        "/custom",
        dependencies=[Depends(require_api_key_with("X-Webhook-Token"))],
    )
    def custom_route():
        return {"ok": True}

    return app


def test_require_api_key_rejects_missing_or_wrong_key(monkeypatch, app):
    monkeypatch.setattr(settings, "api_key", "secret")
    client = TestClient(app)

    resp = client.get("/default")
    assert resp.status_code == 401

    resp = client.get("/default", headers={"X-Api-Key": "wrong"})
    assert resp.status_code == 401


def test_require_api_key_accepts_matching_key(monkeypatch, app):
    monkeypatch.setattr(settings, "api_key", "secret")
    client = TestClient(app)

    resp = client.get("/default", headers={"X-Api-Key": "secret"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_require_api_key_with_respects_custom_header_name(monkeypatch, app):
    monkeypatch.setattr(settings, "api_key", "secret")
    client = TestClient(app)

    resp = client.get("/custom", headers={"X-Api-Key": "secret"})
    assert resp.status_code == 401

    resp = client.get("/custom", headers={"X-Webhook-Token": "secret"})
    assert resp.status_code == 200
