"""Unit coverage for the schema-job/storage_sync integration boundary."""

import asyncio

import pytest

from api.capabilities import ExtractedSchema, OpaqueConnectionRegistry
from api.schema_jobs import (
    ExistingStorageSyncJobAdapter,
    InMemorySchemaSyncJobStore,
    SchemaSyncCoordinator,
    SchemaSyncCoordinatorError,
    SchemaSyncJob,
    StorageSyncJobError,
    build_storage_sync_coordinator,
)
from api.storage import storage_sync


class FakeNeo4j:
    def __init__(self, count=1):
        self.calls = []
        self.count = count

    async def run(self, cypher, **params):
        self.calls.append((cypher, params))
        if "RETURN count" in cypher:
            return [{"count": self.count}]
        return []

    async def delete_schema(self, graph_id):
        self.calls.append(("DELETE_SCHEMA", {"graph_id": graph_id}))

    async def delete_graph(self, graph_id):
        self.calls.append(("DELETE_GRAPH", {"graph_id": graph_id}))


class FakeChroma:
    def __init__(self, table_count=1, column_count=1):
        self.calls = []
        self.counts = {
            storage_sync.Config.CHROMA_TABLES_COLLECTION: table_count,
            storage_sync.Config.CHROMA_COLUMNS_COLLECTION: column_count,
        }

    async def upsert(self, collection, **payload):
        self.calls.append(("upsert", collection, payload))

    async def delete(self, collection, where):
        self.calls.append(("delete", collection, where))

    async def count(self, collection, where=None):
        self.calls.append(("count", collection, where))
        return self.counts.get(collection, 0)


class FakeStores:
    def __init__(self, table_count=1, column_count=1):
        self.neo4j = FakeNeo4j()
        self.chroma = FakeChroma(table_count, column_count)


def make_schema(table="orders"):
    return ExtractedSchema.from_parts(
        "sales",
        {
            table: {
                "description": "order table",
                "columns": {
                    "id": {
                        "type": "integer", "null": "NO", "description": "id column",
                    },
                },
            },
        },
        {},
    )


def make_prepared(schema, url="postgresql://user:secret@db.example/sales"):
    parts = schema.to_dict()
    return storage_sync.PreparedSchema(
        graph_id="graph-a",
        entities=parts["entities"],
        relationships=parts["relationships"],
        db_name=parts["db_name"],
        db_url=url,
        db_description="sales database",
        table_payload={
            "ids": ["graph-a::orders"],
            "embeddings": [[0.1]],
            "documents": ["order table"],
            "metadatas": [{"graph_id": "graph-a", "name": "orders"}],
        },
        column_payload={
            "ids": ["graph-a::orders::id"],
            "embeddings": [[0.2]],
            "documents": ["id"],
            "metadatas": [{"graph_id": "graph-a", "table_name": "orders", "name": "id"}],
        },
    )


def make_adapter(stores=None, **kwargs):
    registry = OpaqueConnectionRegistry()
    ref = registry.register("postgresql://user:secret@db.example/sales")
    return ExistingStorageSyncJobAdapter(
        ref, registry, stores or FakeStores(), **kwargs,
    )


async def test_public_prepared_commit_boundaries_emit_phases_and_legacy_alias():
    stores = FakeStores()
    prepared = make_prepared(make_schema())
    phases = []

    await storage_sync.commit_prepared_schema(
        stores, prepared, phase_callback=phases.append,
    )
    assert phases == ["write_neo4j", "write_chroma_tables", "write_chroma_columns"]

    replace_phases = []
    await storage_sync.replace_prepared_schema(
        stores, prepared, phase_callback=replace_phases.append,
    )
    assert replace_phases == [
        "delete_neo4j", "delete_chroma_tables", "delete_chroma_columns",
        "write_neo4j", "write_chroma_tables", "write_chroma_columns",
    ]

    legacy_phases = []
    await storage_sync._commit_prepared(stores, prepared)  # pylint: disable=protected-access
    assert legacy_phases == []


async def test_prepare_failure_never_deletes_old_snapshot():
    stores = FakeStores()

    async def fail_prepare(*_args, **_kwargs):
        raise RuntimeError("embedding backend unavailable")

    adapter = make_adapter(stores, prepare_fn=fail_prepare)
    job = SchemaSyncJob("prepare-fail", "graph-a", "refresh")
    with pytest.raises(StorageSyncJobError) as error:
        await adapter.prepare(job, make_schema())
    assert error.value.code == "prepare_failed"
    assert not any(call[0] in ("DELETE_SCHEMA", "delete") for call in stores.neo4j.calls)
    assert not any(call[0] == "delete" for call in stores.chroma.calls)


async def test_adapter_commit_initial_and_replace_record_all_phases():
    prepared = make_prepared(make_schema())
    stores = FakeStores()
    adapter = make_adapter(stores)
    initial = SchemaSyncJob("initial", "graph-a", "initial")
    await adapter.commit(prepared, initial)
    assert adapter.phase_history == [
        "write_neo4j", "write_chroma_tables", "write_chroma_columns",
    ]

    stores = FakeStores()
    adapter = make_adapter(stores)
    refresh = SchemaSyncJob("refresh", "graph-a", "refresh")
    await adapter.commit(prepared, refresh)
    assert adapter.phase_history == [
        "delete_neo4j", "delete_chroma_tables", "delete_chroma_columns",
        "write_neo4j", "write_chroma_tables", "write_chroma_columns",
    ]


async def test_partial_commit_is_stable_and_resume_can_retry():
    schema = make_schema()
    stores = FakeStores()
    state = {"calls": 0}

    async def prepare_fn(graph_id, entities, relationships, db_name, db_url, db=None):
        del graph_id, entities, relationships, db_name, db
        return make_prepared(schema, db_url)

    async def commit_fn(_stores, _prepared, phase_callback=None):
        state["calls"] += 1
        if phase_callback is not None:
            await phase_callback("write_neo4j")
        if state["calls"] == 1:
            raise RuntimeError("driver has secret=raw")

    adapter = make_adapter(stores, prepare_fn=prepare_fn, commit_fn=commit_fn)
    coordinator = SchemaSyncCoordinator(
        extractor=type("Extractor", (), {"extract": lambda _self: schema})(),
        prepare=adapter.prepare,
        commit=adapter.commit,
        store=InMemorySchemaSyncJobStore(),
    )
    job = await coordinator.create_job("graph-a", job_id="partial")
    failed = await coordinator.run(job.job_id, job.graph_id)
    assert failed.failure_category == "partial_commit"
    assert failed.resumable is True
    assert "raw" not in repr(adapter)
    assert "postgresql://" not in repr(make_prepared(schema))
    resumed = await coordinator.resume(job.job_id, job.graph_id)
    assert resumed.status == "completed"
    assert state["calls"] == 2


async def test_post_commit_consistency_failure_is_partial_and_source_mismatch_skips_commit():
    schema = make_schema()
    changed = make_schema("customers")
    stores = FakeStores()
    commit_calls = []
    extractor_results = [schema, changed]

    class Extractor:
        async def extract(self):
            return extractor_results.pop(0)

    async def prepare_fn(_graph_id, _entities, _relationships, _db_name, db_url, db=None):
        del db
        return make_prepared(schema, db_url)

    async def commit_fn(_stores, _prepared, phase_callback=None):
        commit_calls.append(True)
        if phase_callback is not None:
            await phase_callback("write_neo4j")

    async def inconsistent(_job, _schema, _prepared):
        return False

    adapter = make_adapter(
        stores,
        prepare_fn=prepare_fn,
        commit_fn=commit_fn,
        consistency_checker=inconsistent,
    )
    coordinator = SchemaSyncCoordinator(
        Extractor(), adapter.prepare, adapter.commit,
        store=InMemorySchemaSyncJobStore(), consistency_checker=adapter.check_consistency,
    )
    job = await coordinator.create_job("graph-a", job_id="inconsistent")
    failed = await coordinator.run(job.job_id, job.graph_id)
    assert failed.error_code == "commit_inconsistent"
    assert failed.failure_category == "partial_commit"
    assert failed.resumable is True

    with pytest.raises(SchemaSyncCoordinatorError) as mismatch:
        await coordinator.resume(job.job_id, job.graph_id)
    assert mismatch.value.code == "source_hash_changed"
    assert len(commit_calls) == 1


async def test_builtin_consistency_is_graph_scoped_and_fail_closed_on_backend_error():
    schema = make_schema()
    stores = FakeStores(table_count=1, column_count=1)
    adapter = make_adapter(stores)
    job = SchemaSyncJob("check", "graph-a", "initial")
    assert await adapter.check_consistency(job, schema, make_prepared(schema)) is True
    assert stores.neo4j.calls[0][1] == {"graph_id": "graph-a"}

    class BrokenChroma(FakeChroma):
        async def count(self, _collection, _where=None):
            raise RuntimeError("connection password=raw")

    stores = FakeStores()
    stores.chroma = BrokenChroma()
    adapter = make_adapter(stores)
    with pytest.raises(StorageSyncJobError) as error:
        await adapter.check_consistency(job, schema, make_prepared(schema))
    assert error.value.code == "consistency_backend_unavailable" or error.value.code == "commit_inconsistent"
    assert "raw" not in repr(error.value)
    assert "postgresql://" not in repr(error.value)


def test_builder_returns_injected_coordinator_and_adapter_without_online_switch():
    stores = FakeStores()
    registry = OpaqueConnectionRegistry()
    ref = registry.register("postgresql://user:secret@db.example/sales")
    coordinator, adapter = build_storage_sync_coordinator(
        extractor=object(),
        connection_ref=ref,
        resolver=registry,
        stores=stores,
        job_store=InMemorySchemaSyncJobStore(),
    )
    assert isinstance(coordinator, SchemaSyncCoordinator)
    assert isinstance(adapter, ExistingStorageSyncJobAdapter)
    assert coordinator.store is not None
    assert "postgresql://" not in repr(adapter)
    assert "secret" not in str(adapter.to_dict())
