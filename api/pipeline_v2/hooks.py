"""Lifecycle hook composition with safe default failure isolation."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Iterable, Optional

from api.observability import QueryExecutionContext

from .models import PipelineError, StageResult


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _hook_name(hook: Any) -> str:
    return type(hook).__name__[:100]


class CompositeLifecycleHook:
    """Run hooks in declaration order; failures are isolated by default."""

    def __init__(self, hooks: Optional[Iterable[Any]] = None, *, fail_fast: bool = False):
        self.hooks = tuple(hooks or ())
        self.fail_fast = fail_fast

    def _handle_failure(
        self,
        context: QueryExecutionContext,
        stage_name: str,
        hook: Any,
        phase: str,
        exc: BaseException,
    ) -> None:
        hook_name = _hook_name(hook)
        if self.fail_fast:
            raise PipelineError(
                code="hook_failed",
                stage=stage_name,
                retryable=False,
                public_message="Lifecycle hook failed",
                cause=exc,
            ) from None
        context.trace.add_warning(f"hook_failed:{hook_name}:{phase}")

    async def before_stage(
        self, context: QueryExecutionContext, stage_name: str, value: Any,
    ) -> Any:
        current = value
        for hook in self.hooks:
            callback = getattr(hook, "before_stage", None)
            if callback is None:
                continue
            try:
                replacement = await _maybe_await(callback(context, stage_name, current))
            except asyncio.CancelledError:  # pylint: disable=try-except-raise
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                self._handle_failure(context, stage_name, hook, "before", exc)
                continue
            if replacement is not None:
                current = replacement
        return current

    async def after_stage(
        self, context: QueryExecutionContext, stage_name: str,
        result: StageResult[Any],
    ) -> StageResult[Any]:
        current = result
        for hook in self.hooks:
            callback = getattr(hook, "after_stage", None)
            if callback is None:
                continue
            try:
                replacement = await _maybe_await(callback(context, stage_name, current))
                if replacement is not None and not isinstance(replacement, StageResult):
                    raise TypeError("after_stage must return StageResult or None")
            except asyncio.CancelledError:  # pylint: disable=try-except-raise
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                self._handle_failure(context, stage_name, hook, "after", exc)
                continue
            if replacement is not None:
                current = replacement
        return current


HookManager = CompositeLifecycleHook


__all__ = ["CompositeLifecycleHook", "HookManager"]
