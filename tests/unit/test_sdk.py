"""M7 SDK 的冒烟测试（非流式、双存储句柄注入）。"""

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.unit
async def test_sdk_constructs_and_injects_stores(monkeypatch):
    from queryweaver_ng.connection import StoresConnection

    # 在不触碰真实 Neo4j 的情况下构建连接 — 驱动初始化是惰性的。
    conn = StoresConnection(neo4j_password="x")
    handle = conn.db
    assert handle.neo4j is not None
    assert handle.chroma is not None


@pytest.mark.unit
async def test_query_returns_query_result(monkeypatch):
    """验证 SDK 的 query() 路径经由核心流水线返回 QueryResult。"""
    from queryweaver_ng.client import QueryWeaver

    async def fake_run_query(user_id, graph_id, chat_data, db=None):
        from api.core.text2sql import _Final, _build_query_result
        yield _Final(_build_query_result(
            sql_query="SELECT 1", results=[{"1": 1}], ai_response="ok",
            is_valid=True, replanning_rounds=1, supplementary_tables=["shipments"],
        ))

    monkeypatch.setattr("api.core.text2sql.run_query", fake_run_query)

    qw = QueryWeaver(neo4j_password="x")
    result = await qw.query("mydb", "hello")
    assert result.sql_query == "SELECT 1"
    assert result.metadata.replanning_rounds == 1
    assert result.supplementary_tables == ["shipments"]
