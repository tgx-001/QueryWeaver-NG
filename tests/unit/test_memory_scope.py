"""内存标识符与元数据过滤器的租户隔离测试。"""

from unittest.mock import MagicMock

import pytest

from api.memory.scope import memory_group_id, query_memory_filter

pytestmark = pytest.mark.unit


def test_group_id_is_stable_opaque_and_tenant_scoped():
    first = memory_group_id("alice", "alice_sales_data")
    assert first == memory_group_id("alice", "alice_sales_data")
    assert first.startswith("qw-memory-")
    assert "alice" not in first
    assert first != memory_group_id("bob", "alice_sales_data")
    assert first != memory_group_id("alice", "alice_other")


def test_query_filter_requires_both_user_and_graph():
    assert query_memory_filter("alice", "alice_sales") == {
        "$and": [
            {"graph_id": {"$eq": "alice_sales"}},
            {"user_id": {"$eq": "alice"}},
        ]
    }


def test_graphiti_memory_is_disabled_without_compatible_credentials(monkeypatch):
    from api.config import Config
    from api.memory.memory_tool import create_graphiti_client

    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setattr(Config, "EMBEDDING_API_KEY", "")

    assert create_graphiti_client(object()) is None


def test_graphiti_memory_uses_generic_compatible_clients(monkeypatch):
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient

    from api.config import Config
    from api.memory.memory_tool import (
        OpenAICompatibleGraphitiEmbedder,
        ReciprocalRankReranker,
        create_graphiti_client,
    )

    monkeypatch.setattr(Config, "LLM_API_KEY", "placeholder-key")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setattr(Config, "LLM_MODEL", "qwen-plus")
    monkeypatch.setattr(Config, "LLM_STRUCTURED_OUTPUT_MODE", "json_object")
    monkeypatch.setattr(Config, "EMBEDDING_API_KEY", "placeholder-key")

    graphiti = create_graphiti_client(MagicMock(spec=Neo4jDriver))

    assert isinstance(graphiti.llm_client, OpenAIGenericClient)
    assert isinstance(graphiti.embedder, OpenAICompatibleGraphitiEmbedder)
    assert isinstance(graphiti.cross_encoder, ReciprocalRankReranker)


@pytest.mark.asyncio
async def test_graphiti_embedder_and_reranker_are_provider_neutral():
    from api.memory.memory_tool import (
        OpenAICompatibleGraphitiEmbedder,
        ReciprocalRankReranker,
    )

    class StubModel:
        @staticmethod
        def embed(text):
            items = text if isinstance(text, list) else [text]
            return [[float(index), 0.5] for index, _ in enumerate(items)]

    embedder = OpenAICompatibleGraphitiEmbedder(StubModel())
    assert await embedder.create("one") == [0.0, 0.5]
    assert await embedder.create_batch(["one", "two"]) == [
        [0.0, 0.5],
        [1.0, 0.5],
    ]

    reranker = ReciprocalRankReranker()
    assert await reranker.rank("query", ["a", "b"]) == [
        ("a", 1.0),
        ("b", 0.5),
    ]
