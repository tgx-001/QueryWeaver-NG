"""Pure orchestrator tests for all stage outcomes and boundaries."""

import asyncio

import pytest

from api.observability import (
    InMemoryObservabilityProvider,
    create_execution_context,
    get_observability_provider,
    set_observability_provider,
)
from api.pipeline_v2 import (
    BufferedPipelineEventSink,
    CompositeLifecycleHook,
    PipelineError,
    PipelineEventSequence,
    PipelineOrchestrator,
    StageResult,
)


def _context(request_id="orchestrator-request"):
    return create_execution_context("user", "graph", request_id=request_id)


class FunctionStage:
    def __init__(self, name, function):
        self.name = name
        self.function = function
        self.calls = 0

    async def run(self, context, value):
        self.calls += 1
        return await self.function(context, value) if asyncio.iscoroutinefunction(self.function) else self.function(context, value)


def success_stage(name, transform):
    return FunctionStage(name, lambda _context, value: StageResult.success(transform(value)))


@pytest.mark.asyncio
async def test_success_chain_and_sink_events_match_returned_events():
    sink = BufferedPipelineEventSink(allocator=PipelineEventSequence())
    first = success_stage("first", lambda value: value + 1)
    second = success_stage("second", lambda value: value * 2)
    context = _context()
    result = await PipelineOrchestrator([first, second], event_sink=sink).run(context, 3)
    assert result.final_result.status == "success"
    assert result.final_result.value == 8
    assert result.last_successful_value == 8
    assert result.events == sink.events
    assert [event.sequence for event in result.events] == [1, 2, 3, 4]
    assert [stage.status for stage in context.trace.stages] == ["success", "success"]


@pytest.mark.asyncio
async def test_skipped_stage_preserves_current_input_for_next_stage():
    skipped = FunctionStage("optional", lambda _context, _value: StageResult.skipped("not needed"))
    second = success_stage("next", lambda value: f"{value}-next")
    result = await PipelineOrchestrator([skipped, second]).run(_context(), "input")
    assert result.final_result.value == "input-next"
    assert result.last_successful_value == "input-next"
    assert result.events[1].payload["status"] == "skipped"


@pytest.mark.asyncio
async def test_after_hook_stage_is_rebound_and_trace_is_published():
    class WrongStageHook:
        async def after_stage(self, context, stage_name, result):
            del context, stage_name
            return StageResult.success(result.value, stage="wrong-stage")

    previous = get_observability_provider()
    provider = InMemoryObservabilityProvider()
    set_observability_provider(provider)
    try:
        context = _context("provider-request")
        result = await PipelineOrchestrator(
            [success_stage("stable-stage", lambda value: value + 1)],
            hooks=CompositeLifecycleHook([WrongStageHook()]),
        ).run(context, 1)
        assert result.final_result.stage == "stable-stage"
        assert len(provider.stages) == 1
        assert provider.stages[0]["name"] == "stable-stage"
    finally:
        set_observability_provider(previous)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["rejected", "failed", "timed_out"])
async def test_terminal_stage_status_short_circuits(status):
    if status == "rejected":
        result_value = StageResult.rejected("policy")
    elif status == "failed":
        result_value = StageResult.failed(reason="failed")
    else:
        result_value = StageResult.timed_out()
    terminal = FunctionStage("terminal", lambda _context, _value: result_value)
    following = success_stage("following", lambda value: value)
    result = await PipelineOrchestrator([terminal, following]).run(_context(), "input")
    assert result.final_result.status == status
    assert following.calls == 0
    assert result.events[-1].final_response is True


@pytest.mark.asyncio
async def test_timeout_maps_to_stable_timed_out_result():
    async def slow(_context, _value):
        await asyncio.sleep(0.05)
        return StageResult.success("late")

    result = await PipelineOrchestrator(
        [FunctionStage("slow", slow)], default_timeout=0.001,
    ).run(_context(), "input")
    assert result.final_result.status == "timed_out"
    assert result.final_result.error.code == "stage_timed_out"
    assert result.final_result.error.public_message == "Pipeline stage timed out"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["pipeline", "unknown", "invalid_result"])
async def test_exceptions_and_non_stage_results_are_stable(mode):
    def run(_context, _value):
        if mode == "pipeline":
            raise PipelineError("known", "stage", True, "known public error")
        if mode == "unknown":
            raise RuntimeError("private implementation detail")
        return "not a StageResult"

    result = await PipelineOrchestrator([FunctionStage("stage", run)]).run(_context(), "input")
    assert result.final_result.status == "failed"
    assert result.final_result.error.code == ("known" if mode == "pipeline" else "invalid_stage_result" if mode == "invalid_result" else "stage_failed")
    assert "private" not in result.final_result.error.public_message


@pytest.mark.asyncio
async def test_cancelled_stage_closes_trace_and_rethrows():
    started = asyncio.Event()

    async def cancellable(_context, _value):
        started.set()
        await asyncio.Event().wait()

    context = _context()
    task = asyncio.create_task(PipelineOrchestrator([FunctionStage("cancel", cancellable)]).run(context, "input"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert context.trace.stages[0].status == "cancelled"
    assert context.trace.stages[0].ended_at is not None


@pytest.mark.asyncio
async def test_sink_failure_isolated_and_each_run_sequence_starts_at_one():
    class BrokenSink:
        async def emit(self, event):
            del event
            raise RuntimeError("sink detail")

    orchestrator = PipelineOrchestrator([success_stage("one", lambda value: value + 1)], event_sink=BrokenSink())
    first_context = _context("one")
    second_context = _context("two")
    first = await orchestrator.run(first_context, 1)
    second = await orchestrator.run(second_context, 1)
    assert [event.sequence for event in first.events] == [1, 2]
    assert [event.sequence for event in second.events] == [1, 2]
    assert first_context.trace.warnings == ["event_sink_failed"]
    assert second.final_result.value == 2


@pytest.mark.asyncio
async def test_empty_stages_return_success_with_initial_value():
    result = await PipelineOrchestrator([]).run(_context(), {"initial": True})
    assert result.final_result.status == "success"
    assert result.final_result.value == {"initial": True}
    assert result.events == ()
