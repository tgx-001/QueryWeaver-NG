"""Event sequence, privacy and legacy adapter tests."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from api.pipeline_v2 import (
    BufferedPipelineEventSink,
    LegacyStreamEventAdapter,
    NoOpPipelineEventSink,
    PipelineEvent,
    PipelineEventSequence,
)


def test_event_payload_is_immutable_bounded_and_redacted():
    event = PipelineEvent.create(
        "query_result",
        "execution",
        "request-1",
        {
            "sql": "SELECT password FROM users",
            "api_key": "raw-key",
            "db_url": "postgresql://db.example/sales",
            "rows": [{"secret": "raw-result"}] * 100,
            "message": "see https://internal.example/result",
            "nested": {"items": [1, 2]},
        },
        allocator=PipelineEventSequence(),
    )
    payload_text = repr(dict(event.payload))
    assert "SELECT password" not in payload_text
    assert "raw-key" not in payload_text
    assert "db.example" not in payload_text
    assert "raw-result" not in payload_text
    assert "internal.example" not in payload_text
    assert event.payload["rows"] == {"count": 100}
    copied_payload = event.to_dict()["payload"]
    copied_payload["new"] = {"blocked": True}
    assert "new" not in event.payload
    with pytest.raises(TypeError):
        event.payload["nested"]["items"] = (3,)
    with pytest.raises(TypeError):
        event.payload["nested"]["items"][0] = 3
    with pytest.raises(TypeError):
        event.payload["new"] = "not allowed"


def test_sequence_allocator_is_unique_across_threads():
    allocator = PipelineEventSequence()
    with ThreadPoolExecutor(max_workers=8) as executor:
        values = list(executor.map(lambda _item: allocator.next(), range(200)))
    assert sorted(values) == list(range(1, 201))


@pytest.mark.asyncio
async def test_buffered_and_noop_sinks_are_bounded():
    allocator = PipelineEventSequence()
    sink_allocator = PipelineEventSequence()
    sink = BufferedPipelineEventSink(allocator=sink_allocator, max_events=2)
    events = [
        PipelineEvent.create("reasoning_step", "stage", "req", {"message": str(index)}, allocator=allocator)
        for index in range(3)
    ]
    await asyncio.gather(*(sink.emit(event) for event in events))
    assert len(sink.events) == 2
    assert [event.sequence for event in sink.events] == [2, 3]
    external = PipelineEvent.create(
        "external", "stage", "req", allocator=PipelineEventSequence(start=100),
    )
    await sink.emit(external)
    assert sink.events[-1].sequence == external.sequence
    await NoOpPipelineEventSink().emit(events[0])


def test_legacy_adapter_preserves_stable_fields_and_unknown_fallback():
    adapter = LegacyStreamEventAdapter()
    known = PipelineEvent.create(
        "reasoning_step", "analysis", "req-2", {"message": "working"},
        allocator=PipelineEventSequence(),
    )
    known_event = adapter.adapt(known)
    assert known_event["type"] == "reasoning_step"
    assert known_event["stage"] == "analysis"
    assert known_event["sequence"] == known.sequence
    unknown = PipelineEvent.create(
        "new_internal_event", "future_stage", "req-2", {"message": "future"},
        allocator=PipelineEventSequence(),
    )
    fallback = adapter(unknown)
    assert fallback["type"] == "reasoning_step"
    assert fallback["event_type"] == "new_internal_event"
    assert fallback["stage"] == "future_stage"
    assert fallback["sequence"] == unknown.sequence


def test_legacy_adapter_recognizes_current_pipeline_event_types():
    adapter = LegacyStreamEventAdapter()
    event_types = [
        "schema_reexploration", "sql_query", "destructive_confirmation",
        "healing_success", "healing_failed", "semantic_repair",
        "analysis_fallback", "schema_fallback", "operation_cancelled",
    ]
    for event_type in event_types:
        event = PipelineEvent.create(event_type, "stage", "req", {"message": "safe"})
        assert adapter.adapt(event)["type"] == event_type
