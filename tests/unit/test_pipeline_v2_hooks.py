"""Lifecycle hook composition tests."""

import asyncio

import pytest

from api.observability import create_execution_context
from api.pipeline_v2 import CompositeLifecycleHook, PipelineError, StageResult


def _context():
    return create_execution_context("user", "graph", request_id="hook-request")


class TransformHook:
    async def before_stage(self, context, stage_name, value):
        del context, stage_name
        return value + 1

    async def after_stage(self, context, stage_name, result):
        del context, stage_name
        return StageResult.success(result.value * 2, stage=result.stage)


class FailingHook:
    async def before_stage(self, context, stage_name, value):
        del context, stage_name, value
        raise RuntimeError("private hook detail")

    async def after_stage(self, context, stage_name, result):
        del context, stage_name, result
        raise RuntimeError("private after detail")


@pytest.mark.asyncio
async def test_hooks_run_in_order_and_can_replace_input_and_result():
    context = _context()
    manager = CompositeLifecycleHook([TransformHook()])
    value = await manager.before_stage(context, "analysis", 2)
    result = await manager.after_stage(context, "analysis", StageResult.success(value))
    assert value == 3
    assert result.value == 6


@pytest.mark.asyncio
async def test_hook_failures_are_isolated_and_warning_is_safe():
    context = _context()
    manager = CompositeLifecycleHook([FailingHook()])
    assert await manager.before_stage(context, "analysis", "original") == "original"
    result = StageResult.success("value")
    assert await manager.after_stage(context, "analysis", result) is result
    assert context.trace.warnings == [
        "hook_failed:FailingHook:before",
        "hook_failed:FailingHook:after",
    ]


@pytest.mark.asyncio
async def test_fail_fast_raises_stable_pipeline_error_without_private_detail():
    context = _context()
    manager = CompositeLifecycleHook([FailingHook()], fail_fast=True)
    with pytest.raises(PipelineError) as exc_info:
        await manager.before_stage(context, "analysis", "value")
    error = exc_info.value
    assert error.code == "hook_failed"
    assert error.public_message == "Lifecycle hook failed"
    assert "private" not in error.public_message


@pytest.mark.asyncio
async def test_cancelled_hook_is_not_swallowed():
    class CancelHook:
        async def before_stage(self, context, stage_name, value):
            del context, stage_name, value
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await CompositeLifecycleHook([CancelHook()]).before_stage(_context(), "stage", 1)
