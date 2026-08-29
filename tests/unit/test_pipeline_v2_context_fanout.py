"""Concurrency, merge, degradation and cancellation tests for context fan-out."""

import asyncio
from time import perf_counter

import pytest

from api.observability import create_execution_context
from api.pipeline_v2.models import (
    QueryInput,
    RetrievedContext,
    StageResult,
    TableContext,
)
from api.pipeline_v2.state import PipelineState
from api.pipeline_v2.stages import ContextFanoutStage
from api.pipeline_v2.stages.context import SchemaMetricRetrievalStage

pytestmark = pytest.mark.unit


def make_state():
    return PipelineState(QueryInput(
        request_id="request-1",
        user_id="user-1",
        graph_id="sales",
        question="show orders",
    ))


def context():
    return create_execution_context("request-1", "sales")


class DelayedStage:
    def __init__(self, result_factory, delay=0.03):
        self.result_factory = result_factory
        self.delay = delay

    async def run(self, _context, state):
        await asyncio.sleep(self.delay)
        return self.result_factory(state)


@pytest.mark.asyncio
async def test_context_tasks_run_concurrently_and_merge_state():
    relevancy = DelayedStage(lambda state: StageResult.success(
        state.evolve(relevancy_result={"answer": "On-topic"}), stage="relevancy",
    ))
    schema = DelayedStage(lambda state: StageResult.success(
        state.evolve(
            raw_schema_tables=(("orders", "d", "[]", ()),),
            retrieved_context=RetrievedContext(
                tables=(TableContext("orders"),), metric_context="metric",
            ),
        ), stage="schema_retrieval",
    ))
    memory = DelayedStage(lambda state: StageResult.success(
        state.evolve(memory_context="memory"), stage="memory",
    ))

    started = perf_counter()
    result = await ContextFanoutStage(relevancy, schema, memory).run(
        context(), make_state(),
    )
    elapsed = perf_counter() - started

    assert result.status == "success"
    assert elapsed < 0.075
    assert result.value.relevancy_result["answer"] == "On-topic"
    assert result.value.memory_context == "memory"
    assert result.value.retrieved_context.memory_context == "memory"
    assert result.value.retrieved_context.tables[0].table_name == "orders"


@pytest.mark.asyncio
async def test_relevancy_failure_fails_open_but_schema_failure_is_terminal():
    relevance_failure = DelayedStage(
        lambda _state: StageResult.failed(reason="provider", stage="relevancy"), 0,
    )
    schema_success = DelayedStage(lambda state: StageResult.success(
        state.evolve(retrieved_context=RetrievedContext(
            tables=(TableContext("orders"),),
        )), stage="schema_retrieval",
    ), 0)
    memory_skip = DelayedStage(
        lambda _state: StageResult.skipped("disabled", stage="memory"), 0,
    )

    result = await ContextFanoutStage(
        relevance_failure, schema_success, memory_skip,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.relevancy_result["answer"] == "On-topic"
    assert result.metadata["relevancy_degraded"] is True

    schema_failure = DelayedStage(
        lambda _state: StageResult.failed(reason="no_schema", stage="schema_retrieval"), 0,
    )
    failed = await ContextFanoutStage(
        relevance_failure, schema_failure, memory_skip,
    ).run(context(), make_state())
    assert failed.status == "failed"
    assert failed.reason == "no_schema"


@pytest.mark.asyncio
async def test_fanout_timeout_cancels_all_children():
    cancelled = 0

    class Slow:
        async def run(self, _context, _state):
            nonlocal cancelled
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled += 1
                raise

    result = await ContextFanoutStage(
        Slow(), Slow(), Slow(), timeout_seconds=0.01,
    ).run(context(), make_state())

    assert result.status == "timed_out"
    assert cancelled == 3


@pytest.mark.asyncio
async def test_fanout_timeout_recovers_schema_from_real_metadata_and_fails_open():
    async def slow_schema(*_args, **_kwargs):
        await asyncio.sleep(10)

    async def metadata_provider(_state):
        return (
            "sales",
            {
                "orders": {
                    "description": "Orders table",
                    "columns": {
                        "id": {"type": "int", "key": "PRIMARY KEY"},
                    },
                    "foreign_keys": [],
                },
            },
            {},
        )

    schema = SchemaMetricRetrievalStage(
        slow_schema,
        schema_fallback=metadata_provider,
        fallback_enabled=True,
    )
    result = await ContextFanoutStage(
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="relevancy"), 10),
        schema,
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="memory"), 10),
        timeout_seconds=0.01,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.retrieved_context.tables[0].table_name == "orders"
    assert result.value.relevancy_result["answer"] == "On-topic"
    assert result.metadata["schema_fallback"] is True
    assert result.metadata["schema_degraded"] is True
    assert result.metadata["relevancy_degraded"] is True
    assert result.metadata["memory_degraded"] is True
    assert result.value.retrieval_summary["fallback_method"] == "database_metadata"


@pytest.mark.asyncio
async def test_fanout_timeout_reuses_completed_schema_without_recovery_call():
    recover_calls = 0

    class CompletedSchema:
        fallback_enabled = True

        async def run(self, _context, state):
            return StageResult.success(
                state.evolve(retrieved_context=RetrievedContext(
                    tables=(TableContext("orders", ("id",)),),
                )),
                stage="schema_retrieval",
            )

        async def recover(self, *_args, **_kwargs):
            nonlocal recover_calls
            recover_calls += 1
            return None

    result = await ContextFanoutStage(
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="relevancy"), 10),
        CompletedSchema(),
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="memory"), 10),
        timeout_seconds=0.01,
    ).run(context(), make_state())

    assert result.status == "success"
    assert recover_calls == 0
    assert result.metadata["schema_reused"] is True
    assert result.metadata["schema_fallback"] is False


@pytest.mark.asyncio
async def test_fanout_timeout_keeps_timeout_when_fallback_fails_or_is_disabled():
    async def slow_schema(*_args, **_kwargs):
        await asyncio.sleep(10)

    calls = 0

    async def unavailable(_state):
        nonlocal calls
        calls += 1
        return None

    failed_context = context()
    failed = await ContextFanoutStage(
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="relevancy"), 10),
        SchemaMetricRetrievalStage(
            slow_schema,
            schema_fallback=unavailable,
            fallback_enabled=True,
        ),
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="memory"), 10),
        timeout_seconds=0.01,
    ).run(failed_context, make_state())
    assert failed.status == "timed_out"
    assert calls == 1
    assert failed_context.trace.metadata["context_fanout"]["status"] == "fallback_failed"
    assert "sql" not in str(failed_context.trace.metadata["context_fanout"]).lower()

    disabled_calls = 0

    async def disabled_provider(_state):
        nonlocal disabled_calls
        disabled_calls += 1
        return [["orders", "Orders", "[]", [{"columnName": "id"}]]]

    disabled = await ContextFanoutStage(
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="relevancy"), 10),
        SchemaMetricRetrievalStage(
            slow_schema,
            schema_fallback=disabled_provider,
            fallback_enabled=False,
        ),
        DelayedStage(lambda _state: StageResult.skipped("unused", stage="memory"), 10),
        timeout_seconds=0.01,
    ).run(context(), make_state())
    assert disabled.status == "timed_out"
    assert disabled_calls == 0
