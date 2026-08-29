"""QueryWeaver-NG 的共享测试 fixture。

使用内存中的 Chroma（EphemeralClient）和轻量级假 Neo4j 存储，用于不依赖
正在运行的 Neo4j 实例的集成测试。针对真实 Neo4j（testcontainer）的完整集成
测试详见 docs/10-testing-milestones.md §10.1。
"""

from unittest.mock import AsyncMock

import pytest

from api.storage.chroma_store import ChromaStore
from api.storage.stores import Stores


class FakeNeo4jStore:
    """记录 Cypher 调用并返回预先设定的结果 — 无需真实的 Neo4j。"""

    def __init__(self):
        self.calls = []
        self.results = []  # 待返回的结果列表，按 FIFO 顺序
        self.default_result = []

    def set_results(self, *results):
        self.results = list(results)

    async def run(self, cypher, **params):
        self.calls.append({"cypher": cypher, "params": params})
        if self.results:
            return self.results.pop(0)
        return list(self.default_result)

    async def verify(self):
        return None

    async def close(self):
        return None

    async def ensure_constraints(self):
        return None

    async def delete_schema(self, graph_id):
        self.calls.append({"cypher": "DELETE_SCHEMA", "graph_id": graph_id})

    async def delete_graph(self, graph_id, memory_group_id=None):
        self.calls.append({
            "cypher": "DELETE_GRAPH",
            "graph_id": graph_id,
            "memory_group_id": memory_group_id,
        })

    async def list_graph_ids(self):
        return []

    async def database_exists(self, graph_id):
        return False


@pytest.fixture
def fake_neo4j():
    return FakeNeo4jStore()


@pytest.fixture
def chroma_store(tmp_path):
    """一个由内存中 EphemeralClient 支撑的 ChromaStore。"""
    store = ChromaStore.__new__(ChromaStore)  # 绕过 PersistentClient 的初始化
    import chromadb
    store.client = chromadb.EphemeralClient()
    store.mode = "ephemeral"
    return store


@pytest.fixture
def stores(fake_neo4j, chroma_store):
    return Stores(neo4j=fake_neo4j, chroma=chroma_store)
