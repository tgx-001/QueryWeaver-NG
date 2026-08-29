"""用户、身份和登录令牌契约回归测试。"""

from types import SimpleNamespace

import pytest

from api.auth import user_management
from api.auth.user_management import _process_user_result, delete_user_token


pytestmark = pytest.mark.unit


def test_existing_identity_with_merged_token_is_successful():
    records = [{
        "provider": "email",
        "provider_user_id": "registered@example.com",
        "identity_email": "registered@example.com",
        "identity_name": "Registered User",
        "picture": None,
        "user_email": "registered@example.com",
        "first_name": "Registered",
        "last_name": "User",
        "is_new_identity": False,
    }]

    success, user_info = _process_user_result(
        records,
        "email",
        "registered@example.com",
        "registered@example.com",
        "Registered User",
    )

    assert success is True
    assert user_info["new_identity"] is False


@pytest.mark.asyncio
async def test_delete_token_detaches_identity_relationship(monkeypatch):
    captured = {}

    class FakeNeo4j:
        @staticmethod
        async def run(cypher, **params):
            captured["cypher"] = cypher
            captured["params"] = params

    monkeypatch.setattr(
        user_management, "db", SimpleNamespace(neo4j=FakeNeo4j())
    )

    await delete_user_token("token-value")

    assert "DETACH DELETE t" in captured["cypher"]
    assert captured["params"] == {"api_token": "token-value"}
