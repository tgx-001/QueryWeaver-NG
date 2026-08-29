"""Offline contract tests for initial schema writes and refreshes."""

import asyncio

import pytest

from api.capabilities import (
    ExistingSchemaRefresherAdapter,
    ExtractedSchema,
    OpaqueConnectionRegistry,
    SchemaRefresherError,
)


SCHEMA = ExtractedSchema.from_parts(
    "sales",
    {"orders": {"columns": {"id": {"type": "integer"}}}},
    {},
)


@pytest.fixture
def refresher_fixture():
    registry = OpaqueConnectionRegistry()
    url = "postgresql://user:password@db.example/sales"
    reference = registry.register(url)
    calls = []

    async def write_schema(graph_id, entities, relationships, *, db_name, db_url, db=None):
        calls.append(("initial", graph_id, entities, relationships, db_name, db_url, db))

    async def refresh_schema(graph_id, entities, relationships, *, db_name, db_url, db=None):
        calls.append(("refresh", graph_id, entities, relationships, db_name, db_url, db))

    adapter = ExistingSchemaRefresherAdapter(
        reference, registry, write_schema, refresh_schema,
    )
    return adapter, registry, reference, url, calls


async def test_initial_and_refresh_modes_use_the_matching_injected_writer(refresher_fixture):
    adapter, _registry, _reference, url, calls = refresher_fixture

    await adapter.apply("graph-a", SCHEMA, mode="initial")
    await adapter.refresh("graph-a", SCHEMA)

    assert [call[0] for call in calls] == ["initial", "refresh"]
    assert all(call[1] == "graph-a" for call in calls)
    assert all(call[4] == "sales" for call in calls)
    assert all(call[5] == url for call in calls)
    assert calls[0][2] == SCHEMA.to_dict()["entities"]
    assert url not in repr(adapter)


async def test_refresher_timeout_and_writer_error_are_stable(refresher_fixture):
    adapter, _registry, _reference, url, _calls = refresher_fixture

    async def slow_writer(*_args, **_kwargs):
        await asyncio.sleep(0.05)

    adapter.write_schema = slow_writer
    with pytest.raises(SchemaRefresherError) as timeout:
        await adapter.initial("graph-a", SCHEMA, timeout_seconds=0.001)
    assert timeout.value.code == "schema_refresh_timeout"
    assert url not in repr(timeout.value)

    async def failed_writer(*_args, **_kwargs):
        raise RuntimeError(f"writer failed for {url}")

    adapter.refresh_schema = failed_writer
    with pytest.raises(SchemaRefresherError) as failed:
        await adapter.refresh("graph-a", SCHEMA)
    assert failed.value.code == "schema_refresh_failed"
    assert url not in repr(failed.value)
    assert "writer failed" not in repr(failed.value)


async def test_refresher_validates_mode_schema_and_resolver(refresher_fixture):
    adapter, registry, reference, _url, _calls = refresher_fixture

    with pytest.raises(SchemaRefresherError) as mode:
        await adapter.apply("graph-a", SCHEMA, mode="other")
    assert mode.value.code == "invalid_mode"
    with pytest.raises(SchemaRefresherError) as schema:
        await adapter.apply("graph-a", {"db_name": "sales"}, mode="initial")
    assert schema.value.code == "invalid_schema"

    registry.remove(reference)
    with pytest.raises(SchemaRefresherError) as missing:
        await adapter.initial("graph-a", SCHEMA)
    assert missing.value.code == "schema_connection_resolve_failed"
