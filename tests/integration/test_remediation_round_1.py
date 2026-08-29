"""第一轮评审-补救工作的回归覆盖测试。"""

import pytest

from api.config import Config
from api.core import text2sql
from api.loaders.base_loader import QueryRows
from api.loaders.postgres_loader import PostgresLoader
from api.memory.scope import memory_group_id, query_memory_filter
from api.storage import storage_sync

pytestmark = pytest.mark.integration


async def test_chroma_memory_filter_prevents_cross_user_reads(stores):
    collection = Config.CHROMA_QUERY_MEMORIES_COLLECTION
    await stores.chroma.upsert(
        collection,
        ids=["alice-memory", "bob-memory"],
        embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        documents=["alice query", "bob query"],
        metadatas=[
            {"user_id": "alice", "graph_id": "shared_graph"},
            {"user_id": "bob", "graph_id": "shared_graph"},
        ],
    )

    alice = await stores.chroma.get(
        collection, where=query_memory_filter("alice", "shared_graph")
    )
    assert alice["ids"] == ["alice-memory"]


async def test_delete_database_clears_all_scoped_collections(stores):
    graph_id = "alice_sales_data"
    for collection in (
        Config.CHROMA_TABLES_COLLECTION,
        Config.CHROMA_COLUMNS_COLLECTION,
        Config.CHROMA_METRICS_COLLECTION,
    ):
        await stores.chroma.upsert(
            collection,
            ids=[f"{collection}-row"],
            embeddings=[[1.0, 0.0, 0.0]],
            documents=["row"],
            metadatas=[{"graph_id": graph_id}],
        )
    await stores.chroma.upsert(
        Config.CHROMA_QUERY_MEMORIES_COLLECTION,
        ids=["alice-row", "bob-row"],
        embeddings=[[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
        documents=["a", "b"],
        metadatas=[
            {"graph_id": graph_id, "user_id": "alice"},
            {"graph_id": graph_id, "user_id": "bob"},
        ],
    )

    await text2sql.delete_database("alice", "sales_data", db=stores)

    delete_call = next(
        call for call in stores.neo4j.calls if call["cypher"] == "DELETE_GRAPH"
    )
    assert delete_call["graph_id"] == graph_id
    assert delete_call["memory_group_id"] == memory_group_id("alice", graph_id)
    for collection in (
        Config.CHROMA_TABLES_COLLECTION,
        Config.CHROMA_COLUMNS_COLLECTION,
        Config.CHROMA_METRICS_COLLECTION,
    ):
        assert await stores.chroma.count(collection, {"graph_id": graph_id}) == 0
    remaining = await stores.chroma.get(
        Config.CHROMA_QUERY_MEMORIES_COLLECTION,
        where={"graph_id": graph_id},
    )
    assert remaining["ids"] == ["bob-row"]


async def test_refresh_preparation_failure_preserves_existing_schema(monkeypatch, stores):
    async def fail_prepare(*_args, **_kwargs):
        raise RuntimeError("embedding unavailable")

    monkeypatch.setattr(storage_sync, "prepare_schema", fail_prepare)
    with pytest.raises(RuntimeError, match="embedding unavailable"):
        await storage_sync.refresh_schema(
            "alice_sales_data", {}, {}, "sales_data", "postgresql://host/sales_data",
            db=stores,
        )

    assert not any(call["cypher"] == "DELETE_SCHEMA" for call in stores.neo4j.calls)


async def test_refresh_preserves_exact_graph_id_with_underscores(monkeypatch):
    calls = []

    async def fake_load(prefix, url, db=None, **kwargs):
        calls.append((prefix, url, db, kwargs))
        yield True, "refreshed"

    monkeypatch.setattr(PostgresLoader, "load", fake_load)
    success, message = await PostgresLoader.refresh_graph_schema(
        "tenant_with_underscores_database_with_underscores",
        "postgresql://host/database_with_underscores",
    )

    assert success is True
    assert message == "refreshed"
    assert calls[0][0] == ""
    assert calls[0][3] == {
        "target_graph_id": "tenant_with_underscores_database_with_underscores",
        "replace_existing": True,
    }


def test_query_rows_remains_list_compatible_with_truncation_metadata():
    rows = QueryRows([{"id": 1}], truncated=True, row_limit=1)
    assert rows == [{"id": 1}]
    assert rows.truncated is True
    assert rows.row_limit == 1
