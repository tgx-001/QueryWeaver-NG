"""P0 execution context and observability contract tests."""

import asyncio
from types import SimpleNamespace

import pytest

from api.observability import (
    InMemoryObservabilityProvider,
    QueryExecutionContext,
    create_execution_context,
    current_execution_context,
    get_observability_provider,
    set_observability_provider,
)
from api.observability.provider import safe_record_event, safe_record_metric, safe_record_stage, safe_start_trace
from api.core import text2sql


pytestmark = pytest.mark.unit


def test_context_and_trace_redact_secrets_and_record_stage_timing():
    context = create_execution_context(
        "user-1",
        "sales",
        namespaced_graph_id="user-1::sales",
        request_id="req-1",
        metadata={
            "database_url": "postgresql://user:password@db.example/sales",
            "api_key": "super-secret",
            "safe": "value",
        },
    )
    stage = context.trace.start_stage("schema_retrieval")
    context.trace.finish_stage(stage)

    payload = context.to_dict()
    assert payload["request_id"] == "req-1"
    assert payload["metadata"]["database_url"] == "[redacted]"
    assert payload["metadata"]["api_key"] == "[redacted]"
    assert "password" not in str(payload)
    assert context.trace.stage_timings["schema_retrieval"] >= 0


def test_provider_failure_isolated_from_pipeline():
    class BrokenProvider:
        def start_trace(self, context):
            raise RuntimeError("provider down")

        def record_stage(self, context, stage):
            raise RuntimeError("stage down")

        def record_metric(self, context, name, value, tags=None):
            raise RuntimeError("metric down")

        def record_event(self, context, name, metadata=None):
            raise RuntimeError("event down")

    previous = get_observability_provider()
    try:
        set_observability_provider(BrokenProvider())
        context = QueryExecutionContext(request_id="req", user_id="u", graph_id="g")
        trace = safe_start_trace(context)
        stage = trace.start_stage("analysis")
        trace.finish_stage(stage)
        safe_record_stage(context, stage)
        safe_record_metric(context, "latency", 1.0)
        safe_record_event(context, "test", {"api_key": "secret"})
        assert any(item.startswith("observability_") for item in trace.warnings)
    finally:
        set_observability_provider(previous)


def test_in_memory_provider_captures_safe_stage_records():
    previous = get_observability_provider()
    provider = InMemoryObservabilityProvider()
    try:
        set_observability_provider(provider)
        context = QueryExecutionContext(
            request_id="req", user_id="u", graph_id="g",
            metadata={"password": "secret"},
        )
        safe_start_trace(context)
        stage = context.trace.start_stage("execution")
        context.trace.finish_stage(stage)
        safe_record_stage(context, stage)
        assert provider.traces[0]["metadata"]["password"] == "[redacted]"
        assert provider.stages[0]["request_id"] == "req"
    finally:
        set_observability_provider(previous)


def _chat(request_id: str):
    return SimpleNamespace(
        chat=["question"],
        result=[],
        instructions=None,
        custom_api_key=None,
        custom_model=None,
        use_user_rules=True,
        use_memory=False,
        request_id=request_id,
    )


@pytest.mark.asyncio
async def test_contextvar_isolated_for_sequential_and_concurrent_requests(monkeypatch):
    observed = []

    async def fake_query(*args, execution_context, **kwargs):
        await asyncio.sleep(0)
        observed.append((
            execution_context.request_id,
            current_execution_context.get().request_id,
        ))
        yield text2sql._Final(text2sql._build_query_result(
            sql_query="SELECT 1",
            results=[],
            ai_response="ok",
            execution_context=execution_context,
        ))

    monkeypatch.setattr(text2sql, "_run_query", fake_query)
    first = await text2sql.collect_result(text2sql.run_query("u", "g", _chat("one")))
    second = await text2sql.collect_result(text2sql.run_query("u", "g", _chat("two")))
    assert first.request_id == "one"
    assert second.request_id == "two"
    assert observed[:2] == [("one", "one"), ("two", "two")]
    assert current_execution_context.get() is None

    observed.clear()
    await asyncio.gather(
        text2sql.collect_result(text2sql.run_query("u", "g", _chat("a"))),
        text2sql.collect_result(text2sql.run_query("u", "g", _chat("b"))),
    )
    assert sorted(observed) == [("a", "a"), ("b", "b")]
    assert current_execution_context.get() is None


@pytest.mark.asyncio
async def test_generator_close_marks_cancelled_and_resets_context(monkeypatch):
    captured = []

    async def fake_query(*args, execution_context, **kwargs):
        captured.append(execution_context)
        yield {"type": "reasoning_step"}
        await asyncio.Event().wait()

    monkeypatch.setattr(text2sql, "_run_query", fake_query)
    generator = text2sql.run_query("u", "g", _chat("close-me"))
    first = await anext(generator)
    assert first["type"] == "reasoning_step"
    assert current_execution_context.get().request_id == "close-me"
    await generator.aclose()
    assert captured[0].trace.status == "cancelled"
    assert current_execution_context.get() is None


@pytest.mark.asyncio
async def test_inner_exception_closes_trace_and_resets_context(monkeypatch):
    captured = []

    async def fake_query(*args, execution_context, **kwargs):
        captured.append(execution_context)
        raise RuntimeError("synthetic failure")
        yield  # make this an async generator

    monkeypatch.setattr(text2sql, "_run_query", fake_query)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        await text2sql.collect_result(text2sql.run_query("u", "g", _chat("error")))
    assert captured[0].trace.status == "error"
    assert current_execution_context.get() is None


@pytest.mark.asyncio
async def test_query_validation_exception_closes_trace_and_resets_context(monkeypatch):
    captured = []
    # This test exercises the Legacy validation boundary explicitly and must
    # not inherit a developer's local gray-release switch from .env.
    monkeypatch.setattr(text2sql.Config, "PIPELINE_V2_ENABLED", False)

    class CapturingProvider:
        def start_trace(self, context):
            captured.append(context)
            return context.trace

        def record_stage(self, *args, **kwargs):
            return None

        def record_metric(self, *args, **kwargs):
            return None

        def record_event(self, *args, **kwargs):
            return None

    previous = get_observability_provider()
    try:
        set_observability_provider(CapturingProvider())
        monkeypatch.setattr(
            text2sql,
            "validate_and_truncate_chat",
            lambda *args, **kwargs: _raise_invalid(),
        )
        with pytest.raises(text2sql.InvalidArgumentError):
            await text2sql.collect_result(text2sql.run_query("u", "g", _chat("validate")))
        assert captured[0].trace.status == "error"
        assert current_execution_context.get() is None
    finally:
        set_observability_provider(previous)


@pytest.mark.asyncio
async def test_confirmed_early_errors_close_trace_and_reset(monkeypatch):
    captured = []

    class CapturingProvider:
        def start_trace(self, context):
            captured.append(context)
            return context.trace

        def record_stage(self, *args, **kwargs):
            return None

        def record_metric(self, *args, **kwargs):
            return None

        def record_event(self, *args, **kwargs):
            return None

    previous = get_observability_provider()
    try:
        set_observability_provider(CapturingProvider())
        monkeypatch.setattr(text2sql, "resolve_graph_name", lambda *args, **kwargs: _raise_invalid())
        with pytest.raises(text2sql.InvalidArgumentError):
            await text2sql.collect_result(text2sql.run_confirmed(
                "u", "g", SimpleNamespace(
                    sql_query="SELECT 1", confirmation="CONFIRM", chat=[],
                    custom_api_key=None, custom_model=None,
                )
            ))
        assert captured[0].trace.status == "error"
        assert current_execution_context.get() is None
    finally:
        set_observability_provider(previous)


def _raise_invalid(*args, **kwargs):
    raise text2sql.InvalidArgumentError("synthetic invalid request")
