"""Tests for the opt-in real-metadata retrieval fallback."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from api.observability import create_execution_context
from api.pipeline_v2 import BufferedDeliveryEventSink, PipelineState, QueryInput, SchemaMetricRetrievalStage
from api.retrieval.schema_fallback import (
    budget_schema_source,
    fetch_schema_fallback,
    normalize_schema_source,
)


def _state() -> PipelineState:
    return PipelineState(QueryInput(
        request_id="request-fallback",
        user_id="user-1",
        graph_id="sales",
        question="show orders",
    ))


def _entities():
    return {
        "orders": {
            "description": "Orders table",
            "columns": {
                "id": {
                    "type": "int",
                    "key": "PRIMARY KEY",
                    "description": "Order identifier",
                    "sample_values": ["secret sample must not escape"],
                },
                "amount": {"type": "decimal", "key": "NONE"},
            },
            "foreign_keys": [],
        },
    }


def test_loader_entities_become_real_budgeted_rows_without_samples():
    result = budget_schema_source(("sales", _entities(), {}))

    assert result is not None
    assert result.tables[0][0] == "orders"
    assert {column["columnName"] for column in result.tables[0][3]} == {"id", "amount"}
    assert "sample_values" not in json.dumps(result.tables)


def test_schema_fallback_obeys_character_budget(monkeypatch):
    monkeypatch.setattr("api.config.Config.SCHEMA_MAX_CONTEXT_CHARS", 120)
    entities = {
        f"table_{index}": {
            "columns": {"id": {"type": "int", "key": "PRIMARY KEY"}},
            "description": "x" * 2_000,
        }
        for index in range(20)
    }

    result = budget_schema_source(("sales", entities, {}))

    assert result is not None
    assert len(json.dumps(result.tables, ensure_ascii=False, default=str)) <= 120
    assert result.truncated is True
    assert result.tables[0][3][0]["columnName"] == "id"


def test_empty_or_columnless_metadata_is_not_fabricated():
    assert normalize_schema_source(("sales", {}, {})) == []
    assert budget_schema_source([["orders", "Orders", "[]", []]]) is None


@pytest.mark.asyncio
async def test_v2_schema_exception_recovers_from_injected_real_metadata():
    calls = []

    async def broken_schema(*_args, **_kwargs):
        raise TimeoutError("provider timeout")

    async def metadata_provider(state):
        calls.append(state)
        return ("sales", _entities(), {})

    sink = BufferedDeliveryEventSink()
    context = create_execution_context("user-1", "sales", request_id="request-fallback")
    result = await SchemaMetricRetrievalStage(
        broken_schema,
        schema_fallback=metadata_provider,
        fallback_enabled=True,
        delivery_sink=sink,
    ).run(context, _state())

    assert result.status == "success"
    assert calls
    assert result.value.retrieved_context.retrieval_source == "database_metadata_fallback"
    assert result.value.raw_schema_tables[0][0] == "orders"
    event = next(item for item in sink.events if item.type == "schema_fallback")
    assert event.payload["method"] == "database_metadata"
    assert event.payload["reason"] == "timeout"
    assert "secret sample" not in str(event.payload)


@pytest.mark.asyncio
async def test_v2_empty_schema_fallback_is_opt_in_and_disabled_is_compatible():
    async def empty_schema(*_args, **_kwargs):
        return []

    async def metadata_provider(_state):
        return [[
            "orders", "Orders", "Foreign keys: []",
            [{"columnName": "id", "keyType": "PRIMARY KEY"}],
        ]]

    recovered = await SchemaMetricRetrievalStage(
        empty_schema,
        schema_fallback=metadata_provider,
        fallback_enabled=True,
    ).run(create_execution_context("u", "g"), _state())
    assert recovered.status == "success"
    assert recovered.value.raw_schema_tables[0][0] == "orders"

    disabled = await SchemaMetricRetrievalStage(
        empty_schema,
        schema_fallback=metadata_provider,
        fallback_enabled=False,
    ).run(create_execution_context("u", "g"), _state())
    assert disabled.status == "failed"
    assert disabled.error.code == "schema_retrieval_empty"


@pytest.mark.asyncio
async def test_v2_bundle_loader_is_used_only_for_real_metadata():
    class Loader:
        @staticmethod
        def _extract_schema(_url):
            return "sales", _entities(), {}

    class Resolver:
        def resolve(self, reference):
            assert reference == "conn_ref"
            return "mysql://user:password@localhost/sales"

    bundle = SimpleNamespace(
        runner=SimpleNamespace(
            loader_class=Loader,
            resolver=Resolver(),
            connection_ref="conn_ref",
            dialect="mysql",
        ),
    )
    state = _state().evolve(capability_bundle=bundle)
    result = await fetch_schema_fallback(state, timeout_seconds=2)

    assert result is not None
    assert result.tables[0][0] == "orders"
    assert "password" not in repr(result)
