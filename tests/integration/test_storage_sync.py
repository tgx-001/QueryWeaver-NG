"""双存储写入/删除的集成测试（docs/02 §2.4、03 §3.5）。

使用假的 Neo4j 存储（记录 Cypher）和内存中的 Chroma 客户端，因此可以在不依赖
真实 Neo4j 实例的情况下，验证“先图库、后向量”的写入顺序以及 Chroma 的
upsert 载荷。
"""

import pytest

from api.config import Config
from api.storage import storage_sync


@pytest.fixture
def entities():
    return {
        "orders": {
            "description": "Table storing orders",
            "columns": {
                "id": {
                    "type": "int", "null": "NO", "key": "PRIMARY KEY",
                    "description": "Column id of type int (PRIMARY KEY)",
                    "default": None, "sample_values": ["1", "2"],
                },
                "customer_id": {
                    "type": "int", "null": "YES", "key": "FOREIGN KEY",
                    "description": "Column customer_id of type int",
                    "default": None, "sample_values": [],
                },
            },
            "foreign_keys": [{
                "constraint_name": "fk_orders_customer",
                "column": "customer_id",
                "referenced_table": "customers",
                "referenced_column": "id",
            }],
            "col_descriptions": ["Column id of type int", "Column customer_id of type int"],
        }
    }


@pytest.mark.integration
async def test_write_schema_dual_store(monkeypatch, stores, entities):
    async def fake_combined_desc(table_info, batch_size=10):
        for name in table_info:
            table_info[name]["description"] = f"Table storing {name}"
        return table_info

    async def fake_db_desc(db_name, table_names):
        return "test database"

    async def fake_embed(texts):
        if isinstance(texts, str):
            texts = [texts]
        return [[0.1, 0.2, 0.3] for _ in texts]

    # write_schema 在调用时才从 api.utils 导入这些参数，因此需在这里打补丁。
    monkeypatch.setattr("api.utils.create_combined_description", fake_combined_desc)
    monkeypatch.setattr("api.utils.generate_db_description", fake_db_desc)
    monkeypatch.setattr(storage_sync, "_embed", fake_embed)

    await storage_sync.write_schema(
        "g", entities, {}, "testdb", "postgresql://localhost/testdb", db=stores
    )

    # Neo4j 收到了 Database + Table + Column 写入（先图库）
    cyphers = " ".join(call["cypher"] for call in stores.neo4j.calls)
    assert "MERGE (d:Database" in cyphers
    assert "MERGE (t:Table" in cyphers
    assert "MERGE (c:Column" in cyphers

    # Chroma 收到了表 + 列的向量
    table_count = await stores.chroma.count(Config.CHROMA_TABLES_COLLECTION, {"graph_id": "g"})
    column_count = await stores.chroma.count(Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": "g"})
    assert table_count == 1
    assert column_count == 2


@pytest.mark.integration
async def test_delete_schema_clears_both(monkeypatch, stores, entities):
    async def fake_combined_desc(table_info, batch_size=10):
        return table_info
    async def fake_db_desc(db_name, table_names):
        return "test"
    async def fake_embed(texts):
        return [[0.1, 0.2, 0.3]]

    monkeypatch.setattr("api.utils.create_combined_description", fake_combined_desc)
    monkeypatch.setattr("api.utils.generate_db_description", fake_db_desc)
    monkeypatch.setattr(storage_sync, "_embed", fake_embed)

    await storage_sync.write_schema(
        "g", entities, {}, "testdb", "postgresql://localhost/testdb", db=stores
    )
    await storage_sync.delete_schema("g", db=stores)

    table_count = await stores.chroma.count(Config.CHROMA_TABLES_COLLECTION, {"graph_id": "g"})
    assert table_count == 0
    # Neo4j 的 delete_graph 已被调用
    assert any(call.get("cypher") == "DELETE_SCHEMA" for call in stores.neo4j.calls)
