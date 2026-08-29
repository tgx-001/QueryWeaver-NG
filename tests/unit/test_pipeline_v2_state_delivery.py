"""State and authorized-delivery contract tests."""

import asyncio
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from api.pipeline_v2 import (
    BufferedDeliveryEventSink,
    DatabaseContext,
    DeliveryEvent,
    DeliveryEventSequence,
    PipelineState,
    QueryInput,
    QueueDeliveryEventSink,
    RetrievedContext,
    TableContext,
)


def make_query(**changes):
    values = {
        "request_id": "request-1",
        "user_id": "user-1",
        "graph_id": "sales",
        "question": "show orders",
    }
    values.update(changes)
    return QueryInput(**values)


def delivery_event(sequence=0, *, final=False):
    return DeliveryEvent(
        type="query_result",
        stage="execution",
        request_id="request-1",
        sequence=sequence,
        occurred_at=datetime.now(timezone.utc),
        final_response=final,
        payload={"sql": "SELECT id FROM orders", "rows": [{"id": 1}]},
    )


def test_pipeline_state_is_immutable_safe_and_evolvable():
    query = make_query(instructions="password=raw-secret")
    state = PipelineState(
        query,
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            database_id="sales",
            database_type="postgresql",
            connection_ref="conn_opaque",
            db_description="sales database",
        ),
        retrieved_context=RetrievedContext(
            tables=(TableContext("orders", ("id",), "orders"),),
        ),
        relevancy_result={"status": "On-topic", "nested": {"value": "ok"}},
        raw_schema_tables=({"name": "orders", "columns": [{"name": "id"}]},),
        capability_bundle=SimpleNamespace(secret="runtime"),
        memory_tool=SimpleNamespace(secret="memory"),
    )
    assert state.to_dict()["database_context"]["connection_ref"] == "conn_opaque"
    serialized = repr(state) + str(state.to_dict())
    assert "password=raw-secret" not in serialized
    assert "runtime" not in serialized
    assert "secret': 'memory'" not in serialized
    assert "postgresql://" not in serialized
    with pytest.raises(TypeError):
        state.relevancy_result["nested"]["value"] = "changed"
    with pytest.raises(TypeError):
        state.raw_schema_tables[0]["columns"][0]["name"] = "changed"
    with pytest.raises(FrozenInstanceError):
        state.namespaced_graph_id = "other"
    changed = state.evolve(memory_context="memory text")
    assert changed is not state
    assert state.memory_context is None
    assert changed.memory_context == "memory text"


def test_delivery_repr_hides_payload_and_explicit_legacy_delivery_exposes_it():
    event = delivery_event(sequence=1, final=True)
    assert "SELECT" not in repr(event)
    assert "rows" not in repr(event)
    legacy = event.to_legacy_dict()
    assert legacy["sql"] == "SELECT id FROM orders"
    assert legacy["rows"] == [{"id": 1}]
    with pytest.raises(TypeError):
        event.payload["sql"] = "changed"


async def test_buffered_delivery_sink_owns_monotonic_sequence():
    sink = BufferedDeliveryEventSink(allocator=DeliveryEventSequence())
    await sink.emit(delivery_event(sequence=99))
    await sink.emit(delivery_event(sequence=1))
    assert [event.sequence for event in sink.events] == [1, 2]


async def test_queue_delivery_sink_close_preserves_final_event_and_cancel_is_ordered():
    sink = QueueDeliveryEventSink()
    await sink.emit(delivery_event(sequence=4))
    await sink.emit(delivery_event(sequence=5, final=True))
    await sink.close()
    received = [event async for event in sink.consume()]
    assert [event.sequence for event in received] == [1, 2]
    assert received[-1].final_response is True
    with pytest.raises(RuntimeError):
        await sink.emit(delivery_event())

    cancelled = QueueDeliveryEventSink()
    await cancelled.emit(delivery_event())
    await cancelled.cancel()
    assert cancelled.cancelled is True
    assert [event.sequence async for event in cancelled.consume()] == [1]


async def test_bounded_queue_close_and_cancel_do_not_block_when_full():
    bounded = QueueDeliveryEventSink(maxsize=1)
    await bounded.emit(delivery_event(final=True))
    await asyncio.wait_for(bounded.close(), timeout=0.1)
    received = [event async for event in bounded.consume()]
    assert len(received) == 1
    assert received[0].final_response is True

    cancelled = QueueDeliveryEventSink(maxsize=1)
    await cancelled.emit(delivery_event(final=True))
    await asyncio.wait_for(cancelled.cancel(), timeout=0.1)
    received = [event async for event in cancelled.consume()]
    assert len(received) == 1
    assert received[0].final_response is True
