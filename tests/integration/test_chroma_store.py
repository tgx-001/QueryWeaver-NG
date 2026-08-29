"""Chroma 适配器的集成测试（docs/02 §2.3）。

这些测试针对内存中的 EphemeralClient 运行，因此自成一体，不依赖 Chroma
服务器即可验证三集合的 upsert/查询/删除语义。
"""

import pytest

from api.config import Config


@pytest.mark.integration
async def test_upsert_and_query_roundtrip(chroma_store):
    await chroma_store.get_or_create_collection(Config.CHROMA_TABLES_COLLECTION)
    await chroma_store.upsert(
        Config.CHROMA_TABLES_COLLECTION,
        ids=["g::orders"],
        embeddings=[[1.0, 0.0, 0.0]],
        documents=["Table storing orders"],
        metadatas=[{"graph_id": "g", "name": "orders"}],
    )
    res = await chroma_store.query(
        Config.CHROMA_TABLES_COLLECTION,
        query_embeddings=[[1.0, 0.0, 0.0]],
        n_results=1,
        where={"graph_id": "g"},
    )
    assert res["ids"][0] == ["g::orders"]
    assert res["metadatas"][0][0]["name"] == "orders"


@pytest.mark.integration
async def test_graph_id_isolation(chroma_store):
    await chroma_store.upsert(
        Config.CHROMA_TABLES_COLLECTION,
        ids=["a::orders"],
        embeddings=[[1.0, 0.0, 0.0]],
        documents=["Table storing orders"],
        metadatas=[{"graph_id": "a", "name": "orders"}],
    )
    res = await chroma_store.query(
        Config.CHROMA_TABLES_COLLECTION,
        query_embeddings=[[1.0, 0.0, 0.0]],
        n_results=1,
        where={"graph_id": "b"},
    )
    assert res["ids"][0] == []


@pytest.mark.integration
async def test_vector_recall_degrades_gracefully(monkeypatch, chroma_store):
    """docs/09 §9.4：Chroma 宕机 → 召回返回空结果，且永不抛出异常（不会 500）。"""
    from api import graph
    from api.storage.stores import Stores

    class FakeNeo4j:
        async def run(self, *a, **k):
            return []

    async def fake_embed(texts):
        return [[0.1, 0.2, 0.3]]

    async def boom_query(*args, **kwargs):
        raise RuntimeError("chroma is down")

    monkeypatch.setattr(graph.Config.EMBEDDING_MODEL, "embed", lambda texts: [[0.1, 0.2, 0.3]])
    monkeypatch.setattr(chroma_store, "query", boom_query)

    stores = Stores(neo4j=FakeNeo4j(), chroma=chroma_store)
    names = await graph._vector_recall(stores, "g", ["orders"], [], top_k=3)
    assert names == []


@pytest.mark.integration
async def test_delete_by_graph(chroma_store):
    await chroma_store.upsert(
        Config.CHROMA_TABLES_COLLECTION,
        ids=["g::orders"],
        embeddings=[[1.0, 0.0, 0.0]],
        documents=["Table storing orders"],
        metadatas=[{"graph_id": "g", "name": "orders"}],
    )
    await chroma_store.delete(Config.CHROMA_TABLES_COLLECTION, {"graph_id": "g"})
    count = await chroma_store.count(Config.CHROMA_TABLES_COLLECTION, {"graph_id": "g"})
    assert count == 0
