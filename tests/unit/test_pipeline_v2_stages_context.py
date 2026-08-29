"""Pure contract tests for the Pipeline V2 front-half business stages."""

import asyncio
from types import SimpleNamespace

import pytest

from api.observability import (
    InMemoryObservabilityProvider,
    create_execution_context,
    get_observability_provider,
    set_observability_provider,
)
from api.pipeline_v2 import (
    BufferedDeliveryEventSink,
    DatabaseContext,
    DatabaseContextStage,
    MemoryContextStage,
    PipelineOrchestrator,
    PipelineState,
    QueryInput,
    RelevancyStage,
    SchemaMetricRetrievalStage,
    PipelineError,
    StageResult,
)


def make_state(*, use_memory=True):
    query = QueryInput(
        request_id="request-1",
        user_id="user-1",
        graph_id="sales",
        question="show orders",
        chat_history=("previous question",),
        use_memory=use_memory,
    )
    return PipelineState(query)


def context():
    return create_execution_context("user-1", "sales", request_id="request-1")


class FakeBundle:
    database_type = "postgresql"
    connection_ref = "conn_opaque"
    dialect = SimpleNamespace(database_type="postgresql")


class FakeFactory:
    def __init__(self):
        self.created = []
        self.released = []
        self.bundle = FakeBundle()

    def create(self, url, read_only=True):
        self.created.append((url, read_only))
        return self.bundle

    def release(self, bundle):
        self.released.append(bundle)
        return True


async def test_database_context_stage_resolves_capability_and_delivers_step_events():
    factory = FakeFactory()
    sink = BufferedDeliveryEventSink()

    async def resolve(user_id, graph_id):
        return f"{user_id}_{graph_id}"

    async def describe(graph_id):
        assert graph_id == "user-1_sales"
        return "sales database", "postgresql://user:secret@db.example/sales"

    async def rules(graph_id):
        return "Only active orders"

    stage = DatabaseContextStage(
        resolve, describe, factory, user_rules_loader=rules, delivery_sink=sink,
    )
    result = await stage.run(context(), make_state())
    assert result.status == "success"
    state = result.value
    assert state.namespaced_graph_id == "user-1_sales"
    assert state.database_context.database_type == "postgresql"
    assert state.database_context.user_rules == "Only active orders"
    assert factory.created == [("postgresql://user:secret@db.example/sales", True)]
    assert [event.payload["message"] for event in sink.events] == [
        "Step 1: Analyzing user query and generating SQL...",
        "Step 1a: Database context loaded",
    ]
    assert "postgresql://" not in str(state.to_dict())
    await state.release_runtime()
    assert factory.released == [factory.bundle]


async def test_database_context_failure_releases_created_capability_and_hides_details():
    factory = FakeFactory()
    rules_started = asyncio.Event()
    release_rules = asyncio.Event()

    async def resolve(_user_id, _graph_id):
        return "user-1_sales"

    async def describe(_graph_id):
        return "sales", "postgresql://user:secret@db.example/sales"

    async def rules(_graph_id):
        rules_started.set()
        await release_rules.wait()
        return "rules"

    stage = DatabaseContextStage(resolve, describe, factory, user_rules_loader=rules)
    task = asyncio.create_task(stage.run(context(), make_state()))
    await rules_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert factory.released == [factory.bundle]


async def test_database_context_missing_url_is_stable_failure_without_factory_call():
    factory = FakeFactory()

    async def resolve(_user_id, _graph_id):
        return "user-1_sales"

    async def describe(_graph_id):
        return "sales", None

    result = await DatabaseContextStage(resolve, describe, factory).run(context(), make_state())
    assert result.status == "failed"
    assert result.error.code == "database_context_failed"
    assert factory.created == []


async def test_relevancy_on_topic_and_off_topic_delivery_contract():
    sink = BufferedDeliveryEventSink()

    async def on_topic(question, _description):
        assert question == "show orders"
        return {"status": "On-topic", "reason": "data request", "suggestions": []}

    state = make_state().evolve(
        database_context=DatabaseContext("sales", "postgresql", "conn_ref", db_description="sales"),
    )
    result = await RelevancyStage(on_topic, delivery_sink=sink).run(context(), state)
    assert result.status == "success"
    assert result.value.relevancy_result["status"] == "On-topic"

    async def off_topic(_question, _description):
        return {"status": "Off-topic", "reason": "not data", "suggestions": ["show orders"]}

    result = await RelevancyStage(off_topic, delivery_sink=sink).run(context(), state)
    assert result.status == "rejected"
    assert sink.events[-1].type == "followup_questions"
    assert sink.events[-1].final_response is True


async def test_relevancy_degraded_result_is_observable_and_continues():
    sink = BufferedDeliveryEventSink()
    execution_context = context()

    async def degraded(_question, _description):
        return {
            "status": "On-topic",
            "reason": "degraded/fail-open: relevancy unavailable (timeout)",
            "suggestions": [],
        }

    result = await RelevancyStage(
        degraded, delivery_sink=sink,
    ).run(execution_context, make_state())

    assert result.status == "success"
    assert result.metadata == {"degraded": True, "fail_open": True}
    assert "relevancy_degraded_fail_open" in execution_context.trace.warnings
    assert sink.events[-1].payload == {
        "message": "Step 1b: Relevancy unavailable; continuing with SQL analysis",
        "degraded": True,
    }


async def test_relevancy_timeout_and_model_failure_are_stable():
    timeout_sink = BufferedDeliveryEventSink()

    async def slow(_question, _description):
        await asyncio.sleep(1)

    timeout = await RelevancyStage(
        slow, timeout_seconds=0.01, delivery_sink=timeout_sink,
    ).run(context(), make_state())
    assert timeout.status == "timed_out"
    assert timeout.error.code == "relevancy_timeout"
    assert "1" not in timeout.error.public_message
    assert [event.type for event in timeout_sink.events] == ["reasoning_step", "error"]
    assert timeout_sink.events[0].payload["message"] == "Step 1b: Relevancy check failed"

    failure_sink = BufferedDeliveryEventSink()
    async def broken(_question, _description):
        raise RuntimeError("api_key=raw-secret")

    failed = await RelevancyStage(broken, delivery_sink=failure_sink).run(context(), make_state())
    assert failed.status == "failed"
    assert failed.error.code == "relevancy_failed"
    assert "raw-secret" not in repr(failed.error)
    assert [event.type for event in failure_sink.events] == ["reasoning_step", "error"]
    assert failure_sink.events[0].payload["message"] == "Step 1b: Relevancy check failed"


async def test_schema_metric_retrieval_runs_metrics_concurrently_and_can_disable_metrics():
    calls = []

    async def schema_finder(graph_id, queries_history, db_description):
        calls.append(("schema", graph_id, queries_history, db_description))
        await asyncio.sleep(0.01)
        return [["orders", "Orders table", "[]", [{"name": "id"}]]]

    async def metric_finder(graph_id, query):
        calls.append(("metric", graph_id, query))
        await asyncio.sleep(0.01)
        return [{"name": "orders", "description": "count"}]

    def formatter(metrics):
        return "metric-context:" + str(len(metrics))

    state = make_state().evolve(
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext("sales", "postgresql", "conn_ref", db_description="sales"),
    )
    result = await SchemaMetricRetrievalStage(
        schema_finder, metric_finder, formatter, metrics_enabled=True,
    ).run(context(), state)
    assert result.status == "success"
    assert len(result.value.retrieved_context.tables) == 1
    assert result.value.metric_context == "metric-context:1"
    assert {call[0] for call in calls} == {"schema", "metric"}

    calls.clear()
    disabled = await SchemaMetricRetrievalStage(
        schema_finder, metric_finder, formatter, metrics_enabled=False,
    ).run(context(), state)
    assert disabled.status == "success"
    assert disabled.value.metric_context is None
    assert [call[0] for call in calls] == ["schema"]


async def test_schema_retrieval_keeps_late_named_options_out_of_optional_slots():
    captured = {}

    async def schema_finder(
        graph_id,
        queries_history,
        db_description=None,
        descriptions=None,
        existing_tables=None,
        include_neighbor=False,
        return_evidence=False,
    ):
        captured.update({
            "graph_id": graph_id,
            "queries_history": queries_history,
            "db_description": db_description,
            "descriptions": descriptions,
            "existing_tables": existing_tables,
            "include_neighbor": include_neighbor,
            "return_evidence": return_evidence,
        })
        return [["orders", "Orders table", "[]", [{"name": "id"}]]]

    state = make_state().evolve(
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "postgresql", "conn_ref", db_description="sales",
        ),
    )
    result = await SchemaMetricRetrievalStage(
        schema_finder, metrics_enabled=False,
    ).run(context(), state)

    assert result.status == "success"
    assert captured == {
        "graph_id": "user-1_sales",
        "queries_history": ("previous question", "show orders"),
        "db_description": "sales",
        "descriptions": None,
        "existing_tables": None,
        "include_neighbor": False,
        "return_evidence": True,
    }


async def test_schema_retrieval_trace_contains_bounded_initial_table_snapshot():
    sink = BufferedDeliveryEventSink()
    provider = InMemoryObservabilityProvider()
    previous_provider = get_observability_provider()
    set_observability_provider(provider)

    async def schema_finder(*_args, **_kwargs):
        return [[
            "orders", "Orders table", "password=hidden",
            [{"name": "id", "description": "column secret"}],
        ]]

    state = make_state().evolve(
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn_ref", dialect="mysql",
            db_description="sales",
        ),
    )
    try:
        result = await SchemaMetricRetrievalStage(
            schema_finder, delivery_sink=sink,
        ).run(context(), state)
    finally:
        set_observability_provider(previous_provider)

    assert result.status == "success"
    internal_event = next(
        event for event in provider.events if event["name"] == "schema_retrieval"
    )
    metadata = internal_event["metadata"]
    assert metadata["source"] == "initial_schema"
    assert metadata["initial_schema_table_names"] == ["orders"]
    assert metadata["final_schema_table_names"] == ["orders"]
    assert metadata["returned_table_names"] == ["orders"]
    assert metadata["returned_table_count"] == 1
    assert metadata["total_table_count"] == 1
    assert "password" not in repr(metadata).lower()
    assert "secret" not in repr(metadata).lower()

    # Retrieval diagnostics remain on the historical public Step 1c event;
    # no new public event is inserted into the legacy-compatible sequence.
    reasoning = [event for event in sink.events if event.type == "reasoning_step"]
    step_1c = next(event for event in reasoning if event.payload["message"].startswith("Step 1c:"))
    assert step_1c.payload["initial_schema_table_names"] == ("orders",)
    assert step_1c.payload["final_schema_table_names"] == ("orders",)
    assert step_1c.payload["returned_table_count"] == 1
    assert all(event.type != "schema_retrieval" for event in sink.events)


async def test_schema_metric_timeout_is_terminal_and_cleans_pending_task():
    async def slow_schema(*_args):
        await asyncio.sleep(1)

    result = await SchemaMetricRetrievalStage(
        slow_schema, timeout_seconds=0.01,
    ).run(context(), make_state())
    assert result.status == "timed_out"
    assert result.error.code == "schema_retrieval_timeout"


async def test_empty_schema_is_terminal_and_never_reaches_analysis():
    async def empty_schema(*_args):
        return []

    sink = BufferedDeliveryEventSink()
    result = await SchemaMetricRetrievalStage(
        empty_schema, delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "failed"
    assert result.error.code == "schema_retrieval_empty"
    assert sink.events[-1].type == "error"
    assert sink.events[-1].payload["error_code"] == "schema_retrieval_empty"


class MemoryTool:
    async def search_memories(self, query):
        return "memory for " + query


async def test_memory_skip_success_and_degraded_failure():
    calls = []

    async def factory(user_id, graph_id):
        calls.append((user_id, graph_id))
        return MemoryTool()

    skipped_sink = BufferedDeliveryEventSink()
    skipped = await MemoryContextStage(
        factory, delivery_sink=skipped_sink,
    ).run(context(), make_state(use_memory=False))
    assert skipped.status == "skipped"
    assert calls == []
    assert skipped_sink.events[0].payload["message"] == (
        "Step 1d: Generating SQL from the selected schema"
    )

    success_sink = BufferedDeliveryEventSink()
    success = await MemoryContextStage(
        factory, delivery_sink=success_sink,
    ).run(context(), make_state())
    assert success.status == "success"
    assert success.value.memory_context == "memory for show orders"
    assert success.value.memory_tool is not None
    assert success_sink.events[0].payload["message"] == (
        "Step 1d: Generating SQL from the selected schema"
    )
    assert success_sink.events[0].payload["degraded"] is False

    degraded_sink = BufferedDeliveryEventSink()
    async def broken_factory(_user_id, _graph_id):
        raise RuntimeError("memory password=raw")

    degraded = await MemoryContextStage(
        broken_factory, delivery_sink=degraded_sink,
    ).run(context(), make_state())
    assert degraded.status == "success"
    assert degraded.value.memory_context is None
    assert degraded.metadata["degraded"] is True
    assert degraded_sink.events[0].payload["message"] == (
        "Step 1d: Generating SQL from the selected schema"
    )
    assert degraded_sink.events[0].payload["degraded"] is True


async def test_memory_timeout_degrades_and_cancellation_releases_database_capability():
    async def slow_factory(_user_id, _graph_id):
        await asyncio.sleep(1)

    degraded = await MemoryContextStage(slow_factory, timeout_seconds=0.01).run(context(), make_state())
    assert degraded.status == "success"
    assert degraded.metadata["reason"] == "memory_timeout"

    released = []

    def release(_bundle):
        released.append(True)

    state = make_state().evolve(
        capability_bundle=object(),
        capability_release=release,
    )
    started = asyncio.Event()

    async def waiting_factory(_user_id, _graph_id):
        started.set()
        await asyncio.sleep(1)

    task = asyncio.create_task(MemoryContextStage(waiting_factory).run(context(), state))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released == [True]


async def test_orchestrator_cancellation_releases_state_capability_owner():
    started = asyncio.Event()
    released = []

    def release(_bundle):
        released.append(True)

    state = make_state().evolve(capability_bundle=object(), capability_release=release)

    class SeedStage:
        name = "seed"

        async def run(self, _context, _value):
            return StageResult.success(state, stage=self.name)

    class WaitingStage:
        name = "waiting"

        async def run(self, _context, _value):
            started.set()
            await asyncio.sleep(1)
            return StageResult.success(_value, stage=self.name)

    task = asyncio.create_task(
        PipelineOrchestrator([SeedStage(), WaitingStage()]).run(context(), state),
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released == [True]


async def test_orchestrator_releases_runtime_on_offtopic_terminal_result():
    bundle = object()
    released = []

    def release(value):
        released.append(value)

    state = make_state().evolve(capability_bundle=bundle, capability_release=release)

    async def off_topic(_question, _description):
        return {"status": "Off-topic", "reason": "not a data question"}

    result = await PipelineOrchestrator(
        [RelevancyStage(off_topic)],
    ).run(context(), state)
    assert result.final_result.status == "rejected"
    assert released == [bundle]


async def test_orchestrator_releases_runtime_on_failed_terminal_stage():
    bundle = object()
    released = []

    def release(value):
        released.append(value)

    state = make_state().evolve(capability_bundle=bundle, capability_release=release)

    class FailedStage:
        name = "failed"

        async def run(self, _context, _value):
            return StageResult.failed(
                PipelineError(
                    code="stage_failed",
                    stage=self.name,
                    retryable=False,
                    public_message="stage failed",
                ),
            )

    result = await PipelineOrchestrator([FailedStage()]).run(context(), state)
    assert result.final_result.status == "failed"
    assert released == [bundle]


async def test_orchestrator_releases_success_state_once_after_all_stages():
    bundle = object()
    released = []
    second_stage_started = asyncio.Event()

    def release(value):
        released.append(value)

    state = make_state().evolve(capability_bundle=bundle, capability_release=release)

    class FirstStage:
        name = "first"

        async def run(self, _context, value):
            return StageResult.success(value.evolve(memory_context="prepared"))

    class SecondStage:
        name = "second"

        async def run(self, _context, value):
            assert released == []
            second_stage_started.set()
            return StageResult.success(value)

    result = await PipelineOrchestrator([FirstStage(), SecondStage()]).run(context(), state)
    assert result.final_result.status == "success"
    assert second_stage_started.is_set()
    assert released == [bundle]
