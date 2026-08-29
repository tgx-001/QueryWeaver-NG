"""Offline contract tests for graph-scoped Chroma schema indexing."""

import pytest

from api.capabilities import ChromaSchemaIndexAdapter, SchemaIndexError
from api.config import Config


class FakeChroma:
    def __init__(self):
        self.queries = []
        self.upserts = []
        self.deletes = []
        self.fail_query = None
        self.fail_upsert = None
        self.fail_delete = None

    async def query(self, collection, query_embeddings, n_results, where=None):
        self.queries.append((collection, query_embeddings, n_results, where))
        if self.fail_query is not None:
            raise self.fail_query
        return {
            "ids": [["graph-a::orders"]],
            "distances": [[0.25]],
            "metadatas": [[{"graph_id": where["graph_id"], "name": "orders"}]],
            "documents": [["Orders table"]],
        }

    async def upsert(self, collection, ids, embeddings, documents, metadatas):
        self.upserts.append((collection, ids, embeddings, documents, metadatas))
        if self.fail_upsert is not None:
            raise self.fail_upsert

    async def delete(self, collection, where):
        self.deletes.append((collection, where))
        if self.fail_delete is not None:
            raise self.fail_delete


@pytest.fixture
def index():
    store = FakeChroma()
    return ChromaSchemaIndexAdapter(store), store


async def test_query_always_uses_fixed_collection_and_graph_scope(index):
    adapter, store = index

    result = await adapter.query_tables("graph-a", [[0.1, 0.2]], n_results=2)
    columns = await adapter.query_columns(
        "graph-a", [[0.3, 0.4]], n_results=1, table_name="orders",
    )

    assert result["ids"] == [["graph-a::orders"]]
    assert columns["documents"] == [["Orders table"]]
    assert store.queries[0][0] == Config.CHROMA_TABLES_COLLECTION
    assert store.queries[0][3] == {"graph_id": "graph-a"}
    assert store.queries[1][0] == Config.CHROMA_COLUMNS_COLLECTION
    assert store.queries[1][3] == {"graph_id": "graph-a", "table_name": "orders"}


async def test_upsert_injects_graph_scope_and_does_not_compute_embeddings(index):
    adapter, store = index
    url_document = "postgresql://user:password@db.example/sales"
    embeddings = [[0.1, 0.2]]

    await adapter.upsert_tables(
        "graph-a",
        ["graph-a::orders"],
        embeddings,
        [url_document],
        [{"name": "orders"}],
    )

    collection, ids, received_embeddings, documents, metadatas = store.upserts[0]
    assert collection == Config.CHROMA_TABLES_COLLECTION
    assert ids == ["graph-a::orders"]
    assert received_embeddings == embeddings
    assert "[redacted-url]" in documents[0]
    assert metadatas == [{"name": "orders", "graph_id": "graph-a"}]


async def test_replace_and_delete_are_scoped_to_graph_and_both_collections(index):
    adapter, store = index

    await adapter.upsert_columns(
        "graph-a", ["graph-a::orders::id"], [[0.1]], ["id"],
        [{"graph_id": "graph-a", "table_name": "orders", "name": "id"}],
        replace=True,
    )
    assert store.deletes == [(Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": "graph-a"})]

    await adapter.delete("graph-a")
    assert store.deletes[-2:] == [
        (Config.CHROMA_TABLES_COLLECTION, {"graph_id": "graph-a"}),
        (Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": "graph-a"}),
    ]


async def test_index_rejects_scope_or_payload_errors_before_store_call(index):
    adapter, store = index

    with pytest.raises(SchemaIndexError) as scope:
        await adapter.upsert_tables(
            "graph-a", ["id"], [[0.1]], ["doc"], [{"graph_id": "graph-b"}],
        )
    assert scope.value.code == "graph_scope_violation"
    with pytest.raises(SchemaIndexError) as embeddings:
        await adapter.query_tables("graph-a", [[float("nan")]])
    assert embeddings.value.code == "invalid_embeddings"
    assert store.upserts == []


async def test_index_errors_hide_underlying_store_details(index):
    adapter, store = index
    secret = "postgresql://user:password@db.example/sales"
    store.fail_query = RuntimeError(f"backend failed {secret}")

    with pytest.raises(SchemaIndexError) as exc_info:
        await adapter.query_tables("graph-a", [[0.1]])

    assert exc_info.value.code == "query_failed"
    assert secret not in repr(exc_info.value)
    assert "backend failed" not in repr(exc_info.value)


async def test_index_rejects_backend_rows_from_another_graph(index):
    adapter, store = index

    async def malicious_query(*_args, **_kwargs):
        return {
            "ids": [["graph-b::orders"]],
            "distances": [[0.1]],
            "metadatas": [[{"graph_id": "graph-b", "name": "orders"}]],
            "documents": [["cross graph row"]],
        }

    store.query = malicious_query
    with pytest.raises(SchemaIndexError) as exc_info:
        await adapter.query_tables("graph-a", [[0.1]])

    assert exc_info.value.code == "graph_scope_violation"
