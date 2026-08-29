"""浏览器前端依赖的 `/api/v1` 与 CSRF 基础契约。"""

import pytest
from fastapi.testclient import TestClient

from api.app_factory import create_app


pytestmark = pytest.mark.integration


def test_v1_meta_endpoint_and_legacy_compatibility():
    client = TestClient(create_app(), raise_server_exceptions=False)
    assert client.get("/api/v1/version").status_code == 200
    assert client.get("/version").status_code == 200


def test_v1_email_signup_is_csrf_exempt_but_other_writes_are_protected():
    client = TestClient(create_app(), raise_server_exceptions=False)
    # 空 body 走到 FastAPI 参数校验（422），证明没有被 CSRF 中间件抢先拒绝。
    assert client.post("/api/v1/signup/email", json={}).status_code == 422
    protected = client.post("/api/v1/graphs/example/metric-imports")
    assert protected.status_code == 403
    assert protected.json()["detail"] == "CSRF token missing or invalid"


def test_openapi_exposes_v1_only():
    client = TestClient(create_app(), raise_server_exceptions=False)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/graphs/{graph_id}/metric-imports" in paths
    assert "/api/v1/database" in paths
    assert "/api/v1/database/discover" in paths
    assert "/api/v1/history" in paths
    assert "/api/v1/history/{history_id}/download" in paths
    assert "/graphs/{graph_id}/metric-imports" not in paths


def test_email_login_sets_http_only_cookie_only_after_token_is_persisted(monkeypatch):
    async def fake_authenticate(email, _password):
        return True, {"identity": {
            "provider_user_id": email,
            "email": email,
            "name": "Test User",
        }}

    async def persist_success(*_args, **_kwargs):
        return True, {"new_identity": False}

    monkeypatch.setattr("api.routes.auth._authenticate_email_user", fake_authenticate)
    monkeypatch.setattr("api.auth.oauth_handlers.ensure_user_in_organizations", persist_success)
    client = TestClient(create_app(), raise_server_exceptions=False)
    response = client.post(
        "/api/v1/login/email",
        json={"email": "user@example.com", "password": "strong-password"},
    )
    assert response.status_code == 200
    assert "api_token=" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]

    deleted_tokens = []

    async def persist_failure(*_args, **_kwargs):
        return False, None

    async def capture_deleted_token(token):
        deleted_tokens.append(token)

    monkeypatch.setattr("api.auth.oauth_handlers.ensure_user_in_organizations", persist_failure)
    monkeypatch.setattr("api.routes.auth.delete_user_token", capture_deleted_token)
    failed_client = TestClient(create_app(), raise_server_exceptions=False)
    failed = failed_client.post(
        "/api/v1/login/email",
        json={"email": "user@example.com", "password": "strong-password"},
    )
    assert failed.status_code == 500
    assert "api_token=" not in failed.headers.get("set-cookie", "")
    assert len(deleted_tokens) == 1
