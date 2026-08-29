"""Gray-release facade and default stage assembly contracts."""

import asyncio
from types import SimpleNamespace

import pytest

from api.config import Config, resolve_pipeline_v2_enabled
from api.agents.utils import model_retry_budget_seconds
from api.core import text2sql
from api.observability import create_execution_context
from api.core.result_models import QueryResult
from api.pipeline_v2 import (
    AnalysisAndReplanStage,
    DatabaseContextStage,
    DeliveryEvent,
    MemoryContextStage,
    PipelineOutput,
    PipelineV2Facade,
    RelevancyStage,
    ResponseAndPersistenceStage,
    SchemaMetricRetrievalStage,
    SqlExecutionAndHealingStage,
    SqlGovernanceStage,
    PipelineError,
    StageResult,
    build_default_stages,
)


pytestmark = pytest.mark.unit


def _chat(**changes):
    values = {
        "chat": ["previous question", "show orders"],
        "result": ["previous answer"],
        "instructions": None,
        "custom_api_key": "placeholder-key",
        "custom_model": "test-model",
        "use_user_rules": True,
        "use_memory": False,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize("raw", ["0", "false", "no", "off"])
def test_pipeline_v2_switch_is_strict_and_disabled_by_default(raw):
    assert resolve_pipeline_v2_enabled({}) is False
    assert resolve_pipeline_v2_enabled({"PIPELINE_V2_ENABLED": raw}) is False


@pytest.mark.parametrize("raw", ["1", "true", "yes", "on"])
def test_pipeline_v2_switch_accepts_only_true_tokens(raw):
    assert resolve_pipeline_v2_enabled({"PIPELINE_V2_ENABLED": raw}) is True


def test_pipeline_v2_switch_rejects_ambiguous_values():
    with pytest.raises(ValueError, match="PIPELINE_V2_ENABLED"):
        resolve_pipeline_v2_enabled({"PIPELINE_V2_ENABLED": "maybe"})


def test_default_factory_contains_eight_real_business_stages_without_legacy_bridge():
    stages = build_default_stages(
        user_id="user-1",
        graph_id="sales",
        custom_api_key="placeholder-key",
        custom_model="test-model",
    )
    assert [type(stage) for stage in stages] == [
        DatabaseContextStage,
        RelevancyStage,
        SchemaMetricRetrievalStage,
        MemoryContextStage,
        AnalysisAndReplanStage,
        SqlGovernanceStage,
        SqlExecutionAndHealingStage,
        ResponseAndPersistenceStage,
    ]
    assert not any("legacy" in type(stage).__name__.lower() for stage in stages)
    assert Config.PIPELINE_V2_ENABLED is False or isinstance(Config.PIPELINE_V2_ENABLED, bool)
    assert stages[1].timeout_seconds >= (
        model_retry_budget_seconds(Config.RELEVANCY_TIMEOUT_SECONDS) + 1.0
    )
    assert stages[2].timeout_seconds == Config.SCHEMA_RETRIEVAL_TIMEOUT_SECONDS
    assert stages[4].timeout_seconds >= (
        model_retry_budget_seconds(Config.LLM_REQUEST_TIMEOUT_SECONDS) + 1.0
    )
    assert stages[6].timeout_seconds == Config.QUERY_TIMEOUT_SECONDS
    assert stages[7].timeout_seconds == Config.RESPONSE_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_default_factory_can_run_all_eight_stages_with_injected_dependencies():
    class Runner:
        async def execute(self, _sql, *, timeout_seconds=None, max_rows=None):
            del timeout_seconds, max_rows
            return [{"id": 1}]

    class CapabilityFactory:
        def __init__(self):
            self.released = []
            self.bundle = SimpleNamespace(
                database_type="postgresql",
                connection_ref="opaque-ref",
                dialect=SimpleNamespace(database_type="postgresql"),
                runner=Runner(),
            )

        def create(self, _url, read_only=True):
            assert read_only is True
            return self.bundle

        def release(self, bundle):
            self.released.append(bundle)

    capability_factory = CapabilityFactory()

    class Analyzer:
        async def get_analysis(
            self,
            user_query,
            combined_tables,
            db_description,
            instructions=None,
            memory_context=None,
            database_type=None,
            user_rules_spec=None,
            metric_context=None,
        ):
            del (
                user_query,
                combined_tables,
                db_description,
                instructions,
                memory_context,
                database_type,
                user_rules_spec,
                metric_context,
            )
            return {
                "is_sql_translatable": True,
                "sql_query": "SELECT id FROM orders",
                "confidence": 90,
                "explanation": "read orders",
                "missing_information": [],
                "ambiguities": [],
            }

    async def evaluator(*_args, **_kwargs):
        return {
            "enabled": False,
            "mode": "observe",
            "phase": "generated",
            "status": "disabled",
            "allowed": True,
            "inspection": {},
            "violations": [],
        }

    async def run():
        return [
            item async for item in PipelineV2Facade(dependencies={
                "graph_resolver": lambda *_args: "user-1_sales",
                "db_description_loader": lambda *_args: ("Orders database", "postgresql://db/sales"),
                "user_rules_loader": lambda *_args: "",
                "capability_factory": capability_factory,
                "relevancy_checker": lambda *_args: {
                    "status": "On-topic", "reason": "database", "suggestions": [],
                },
                "schema_finder": lambda *_args, **_kwargs: [[
                    "orders", "orders", "[]", [{"name": "id", "dataType": "integer"}],
                ]],
                "metric_finder": lambda *_args: [],
                "metrics_enabled": False,
                "memory_factory": lambda *_args: None,
                "analyzer_factory": lambda *_args: Analyzer(),
                "governance_evaluator": evaluator,
                "formatter": lambda *_args: "There is one order.",
                "persistence": None,
            }).stream("user-1", "sales", _chat())]

    items = await run()
    result = items[-1].value
    assert result.sql_query == "SELECT id FROM orders"
    assert result.results == [{"id": 1}]
    assert result.is_valid is True
    assert capability_factory.released == [capability_factory.bundle]


def test_facade_builds_query_input_without_duplicate_current_question():
    observed = {}

    def factory(**kwargs):
        observed.update(kwargs)
        sink = kwargs["delivery_sink"]

        class Stage:
            name = "fake_response"

            async def run(self, context, value):
                await sink.emit(DeliveryEvent.create(
                    "ai_response",
                    self.name,
                    context.request_id,
                    {"message": "done"},
                    final_response=True,
                ))
                return StageResult.success(PipelineOutput(
                    sql="SELECT id FROM orders",
                    results=({"id": 1},),
                    ai_response="done",
                    confidence=0.9,
                ))

        return (Stage(),)

    async def run():
        context = create_execution_context("user-1", "sales", request_id="facade-1")
        items = []
        async for item in PipelineV2Facade(stage_factory=factory).stream(
            "user-1", "sales", _chat(), execution_context=context,
        ):
            items.append(item)
        return items

    items = asyncio.run(run())
    final = items[-1].value
    assert observed["queries_history"] == ["previous question", "show orders"]
    assert final.sql_query == "SELECT id FROM orders"
    assert final.results == [{"id": 1}]
    assert final.request_id == "facade-1"
    assert [item["type"] for item in items[:-1]] == ["ai_response"]


def test_facade_rejected_followup_maps_without_runtime_error():
    def factory(**kwargs):
        sink = kwargs["delivery_sink"]

        class Stage:
            name = "relevancy"

            async def run(self, context, value):
                await sink.emit(DeliveryEvent.create(
                    "followup_questions",
                    self.name,
                    context.request_id,
                    {"message": "Off topic question: not database-related"},
                    final_response=True,
                ))
                return StageResult.rejected("off_topic")

        return (Stage(),)

    async def run():
        items = []
        async for item in PipelineV2Facade(stage_factory=factory).stream(
            "user-1", "sales", _chat(),
        ):
            items.append(item)
        return items

    items = asyncio.run(run())
    result = items[-1].value
    assert result.is_valid is False
    assert result.error_message is None
    assert result.ai_response.startswith("Off topic question")


def test_facade_keeps_confirmation_message_at_explicit_delivery_boundary():
    confirmation = "The generated SQL query will perform a DELETE operation:\n\nSQL:\nDELETE FROM orders"

    def factory(**kwargs):
        sink = kwargs["delivery_sink"]

        class Stage:
            name = "sql_governance"

            async def run(self, context, value):
                await sink.emit(DeliveryEvent.create(
                    "destructive_confirmation",
                    self.name,
                    context.request_id,
                    {"message": confirmation, "sql_query": "DELETE FROM orders"},
                ))
                return StageResult.success(PipelineOutput(
                    sql="DELETE FROM orders",
                    ai_response="[redacted]",
                    is_valid=True,
                    is_destructive=True,
                    requires_confirmation=True,
                ))

        return (Stage(),)

    async def run():
        items = []
        async for item in PipelineV2Facade(stage_factory=factory).stream(
            "user-1", "sales", _chat(),
        ):
            items.append(item)
        return items

    result = asyncio.run(run())[-1].value
    assert result.ai_response == confirmation
    assert result.sql_query == "DELETE FROM orders"


@pytest.mark.asyncio
async def test_text2sql_opt_in_branch_delegates_without_touching_legacy_helpers(monkeypatch):
    calls = {}

    async def fake_pipeline(user_id, graph_id, chat_data, db=None, *, execution_context):
        calls.update({
            "user_id": user_id,
            "graph_id": graph_id,
            "chat_data": chat_data,
            "db": db,
            "request_id": execution_context.request_id,
        })
        yield {"type": "reasoning_step", "message": "v2"}
        yield text2sql._Final(QueryResult(
            sql_query="SELECT 1",
            results=[],
            ai_response="done",
        ))

    from api.pipeline_v2 import facade as facade_module
    monkeypatch.setattr(Config, "PIPELINE_V2_ENABLED", True)
    monkeypatch.setattr(facade_module, "run_pipeline_v2", fake_pipeline)
    context = create_execution_context("user-1", "sales", request_id="branch-1")
    request = _chat()
    events = []
    async for event in text2sql._run_query(
        "user-1", "sales", request, db="sentinel-db", execution_context=context,
    ):
        events.append(event)
    assert events[0] == {"type": "reasoning_step", "message": "v2"}
    assert events[-1].value.sql_query == "SELECT 1"
    assert calls["db"] == "sentinel-db"
    assert calls["request_id"] == "branch-1"


@pytest.mark.asyncio
async def test_facade_client_close_cancels_producer():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    def factory(**kwargs):
        class Stage:
            name = "blocking"

            async def run(self, _context, _value):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        return (Stage(),)

    generator = PipelineV2Facade(stage_factory=factory).stream(
        "user-1", "sales", _chat(),
    )
    task = asyncio.create_task(generator.__anext__())
    await started.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await generator.aclose()
    await asyncio.sleep(0)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_facade_own_context_marks_stable_technical_failure_as_error(monkeypatch):
    from api.pipeline_v2 import facade as facade_module

    captured = {}
    real_create_context = facade_module.create_execution_context

    def capture_context(*args, **kwargs):
        context = real_create_context(*args, **kwargs)
        captured["context"] = context
        return context

    monkeypatch.setattr(facade_module, "create_execution_context", capture_context)

    def factory(**_kwargs):
        class FailedStage:
            name = "technical_failure"

            async def run(self, _context, _value):
                return StageResult.failed(
                    PipelineError(
                        code="stage_failed",
                        stage=self.name,
                        retryable=False,
                        public_message="Pipeline stage failed",
                    ),
                )

        return (FailedStage(),)

    items = [
        item async for item in PipelineV2Facade(stage_factory=factory).stream(
            "user-1", "sales", _chat(),
        )
    ]

    assert items[-1].value.error_message == "Pipeline stage failed"
    assert captured["context"].trace.status == "error"


@pytest.mark.asyncio
async def test_facade_own_context_keeps_offtopic_rejection_as_success(monkeypatch):
    from api.pipeline_v2 import facade as facade_module

    captured = {}
    real_create_context = facade_module.create_execution_context

    def capture_context(*args, **kwargs):
        context = real_create_context(*args, **kwargs)
        captured["context"] = context
        return context

    monkeypatch.setattr(facade_module, "create_execution_context", capture_context)

    def factory(**kwargs):
        sink = kwargs["delivery_sink"]

        class RejectedStage:
            name = "relevancy"

            async def run(self, context, _value):
                await sink.emit(DeliveryEvent.create(
                    "followup_questions",
                    self.name,
                    context.request_id,
                    {"message": "Off topic question: not database-related"},
                    final_response=True,
                ))
                return StageResult.rejected("off_topic")

        return (RejectedStage(),)

    items = [
        item async for item in PipelineV2Facade(stage_factory=factory).stream(
            "user-1", "sales", _chat(),
        )
    ]

    assert items[-1].value.error_message is None
    assert captured["context"].trace.status == "success"
