"""Offline contract tests for schema extraction capability."""

import time

import pytest

from api.capabilities import (
    DialectRegistry,
    ExtractedSchema,
    LoaderSchemaExtractor,
    OpaqueConnectionRegistry,
    SchemaCapabilityError,
)


SCHEMA_PARTS = (
    "sales",
    {
        "orders": {
            "description": "Orders table",
            "columns": {"id": {"type": "integer", "null": "NO"}},
        },
    },
    {"fk_orders_customer": [{"from": "orders", "to": "customers"}]},
)


class FakePostgresLoader:
    result = SCHEMA_PARTS
    delay_seconds = 0.0
    failure = None

    @classmethod
    def _extract_schema(cls, connection_url):
        if cls.delay_seconds:
            time.sleep(cls.delay_seconds)
        if cls.failure is not None:
            raise cls.failure
        assert connection_url.startswith("postgresql://")
        return cls.result


class FakeMySQLLoader(FakePostgresLoader):
    @classmethod
    def _extract_schema(cls, connection_url):
        if cls.delay_seconds:
            time.sleep(cls.delay_seconds)
        if cls.failure is not None:
            raise cls.failure
        assert connection_url.startswith("mysql://")
        return cls.result


class FakeSnowflakeLoader(FakePostgresLoader):
    @classmethod
    def _extract_schema(cls, connection_url):
        if cls.delay_seconds:
            time.sleep(cls.delay_seconds)
        if cls.failure is not None:
            raise cls.failure
        assert connection_url.startswith("snowflake://")
        return cls.result


@pytest.mark.parametrize(
    ("dialect", "loader", "url"),
    [
        ("postgresql", FakePostgresLoader, "postgresql://user:password@db.example/sales"),
        ("mysql", FakeMySQLLoader, "mysql://user:password@db.example/sales"),
        ("snowflake", FakeSnowflakeLoader, "snowflake://user:password@account.example/sales"),
    ],
)
async def test_loader_schema_extractor_supports_three_dialects_and_stays_opaque(
    dialect, loader, url,
):
    registry = OpaqueConnectionRegistry()
    reference = registry.register(url)
    extractor = LoaderSchemaExtractor(
        loader, reference, registry, DialectRegistry().get(dialect),
    )

    result = await extractor.extract()

    assert isinstance(result, ExtractedSchema)
    assert result.db_name == "sales"
    assert result.source_hash == ExtractedSchema.from_parts(*SCHEMA_PARTS).source_hash
    assert result.to_dict()["entities"]["orders"]["columns"]["id"]["type"] == "integer"
    assert url not in repr(result)
    assert url not in repr(extractor)
    assert extractor.capability_metadata["cooperative_cancellation"] is False


def test_extracted_schema_is_deeply_immutable_and_hash_is_order_independent():
    first = ExtractedSchema.from_parts(
        "sales",
        {"a": {"columns": {"id": {"type": "integer"}}}, "b": {}},
        {"rel": [{"from": "a", "to": "b"}]},
    )
    second = ExtractedSchema.from_parts(
        "sales",
        {"b": {}, "a": {"columns": {"id": {"type": "integer"}}}},
        {"rel": [{"from": "a", "to": "b"}]},
    )

    assert first.source_hash == second.source_hash
    with pytest.raises(TypeError):
        first.entities["a"] = {}
    exported = first.to_dict()
    exported["entities"]["a"]["columns"]["id"]["type"] = "text"
    assert first.entities["a"]["columns"]["id"]["type"] == "integer"


def test_source_hash_ignores_descriptions_samples_and_relationship_notes():
    base_entities = {
        "orders": {
            "description": "LLM description A",
            "columns": {
                "id": {
                    "type": "integer", "null": "NO", "key": "PRIMARY KEY",
                    "description": "Column prose A", "sample_values": ["1", "2"],
                },
            },
            "foreign_keys": {
                frozenset({"constraint_name", "fk_customer"})
            },
        },
    }
    changed_prose = {
        "orders": {
            "description": "LLM description B",
            "columns": {
                "id": {
                    "type": "integer", "null": "NO", "key": "PRIMARY KEY",
                    "description": "Column prose B", "sample_values": ["99"],
                },
            },
            "foreign_keys": {
                frozenset({"constraint_name", "fk_customer"})
            },
        },
    }
    relationships_a = {
        "fk_customer": [{"from": "orders", "to": "customers", "note": "note A"}],
    }
    relationships_b = {
        "fk_customer": [{"from": "orders", "to": "customers", "note": "note B"}],
    }

    assert ExtractedSchema.from_parts("sales", base_entities, relationships_a).source_hash == (
        ExtractedSchema.from_parts("sales", changed_prose, relationships_b).source_hash
    )


def test_source_hash_changes_for_structural_column_or_relationship_change():
    base = ExtractedSchema.from_parts(*SCHEMA_PARTS)
    changed_type = ExtractedSchema.from_parts(
        "sales",
        {
            "orders": {
                "columns": {"id": {"type": "text", "null": "NO"}},
            },
        },
        SCHEMA_PARTS[2],
    )
    changed_relationship = ExtractedSchema.from_parts(
        "sales",
        SCHEMA_PARTS[1],
        {"fk_orders_customer": [{"from": "orders", "to": "accounts"}]},
    )

    assert base.source_hash != changed_type.source_hash
    assert base.source_hash != changed_relationship.source_hash


async def test_schema_extractor_timeout_connection_and_loader_errors_are_stable():
    url = "postgresql://user:password@db.example/sales"
    registry = OpaqueConnectionRegistry()
    reference = registry.register(url)
    extractor = LoaderSchemaExtractor(FakePostgresLoader, reference, registry, "postgresql")

    FakePostgresLoader.delay_seconds = 0.05
    with pytest.raises(SchemaCapabilityError) as timeout:
        await extractor.extract(timeout_seconds=0.001)
    assert timeout.value.code == "schema_timeout"
    assert url not in repr(timeout.value)
    FakePostgresLoader.delay_seconds = 0.0

    registry.remove(reference)
    with pytest.raises(SchemaCapabilityError) as missing:
        await extractor.extract()
    assert missing.value.code == "schema_connection_resolve_failed"

    registry = OpaqueConnectionRegistry()
    reference = registry.register(url)
    extractor = LoaderSchemaExtractor(FakePostgresLoader, reference, registry, "postgresql")
    FakePostgresLoader.failure = RuntimeError(f"driver secret={url}")
    with pytest.raises(SchemaCapabilityError) as failed:
        await extractor.extract()
    assert failed.value.code == "schema_extraction_failed"
    assert url not in repr(failed.value)
    assert "driver secret" not in repr(failed.value)
    FakePostgresLoader.failure = None


@pytest.mark.parametrize("bad_result", [None, ("sales", {},), ("sales", [], {})])
async def test_schema_extractor_rejects_bad_loader_results(bad_result):
    url = "postgresql://user:password@db.example/sales"
    registry = OpaqueConnectionRegistry()
    reference = registry.register(url)
    extractor = LoaderSchemaExtractor(FakePostgresLoader, reference, registry, "postgresql")
    FakePostgresLoader.result = bad_result

    with pytest.raises(SchemaCapabilityError) as exc_info:
        await extractor.extract()

    assert exc_info.value.code == "schema_invalid_result"
    FakePostgresLoader.result = SCHEMA_PARTS
