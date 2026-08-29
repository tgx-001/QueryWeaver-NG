"""Dependency-injected offline evaluation runner.

This module intentionally does not recreate the Text2SQL pipeline.  A caller
injects a pipeline invoker and a SQL runner; the optional online adapter simply
consumes the existing ``run_query`` event generator.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Optional, Protocol, runtime_checkable

import sqlglot

from api.core.pipeline import detect_destructive_operation

from .models import (
    EvaluationReport,
    EvaluationResult,
    PipelineInvocation,
    SqlExecutionArtifact,
    SqlTestCase,
    _bounded_text,
)
from .normalize import artifact_error, artifact_from_rows, compare_artifacts
from .trace_adapter import PipelineEventAdapter, merge_stage_timings


@runtime_checkable
class PipelineInvoker(Protocol):
    """Callable contract for one case's existing Text2SQL pipeline."""

    async def __call__(self, case: SqlTestCase) -> PipelineInvocation: ...


@runtime_checkable
class SqlRunner(Protocol):
    """Callable contract for a read-only SQL execution profile."""

    async def __call__(self, case: SqlTestCase, sql: str) -> Any: ...


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _invoke_target(target: Any, *args: Any) -> Any:
    if target is None:
        raise RuntimeError("injected evaluator target is not configured")
    if callable(target):
        return await _maybe_await(target(*args))
    method = getattr(target, "execute", None)
    if method is None:
        method = getattr(target, "invoke", None)
    if method is None:
        raise TypeError("injected evaluator target must be callable or expose execute/invoke")
    return await _maybe_await(method(*args))


def _event_types(invocation: PipelineInvocation) -> set[str]:
    values = invocation.metadata.get("event_types", [])
    result = {str(value) for value in values} if isinstance(values, (list, tuple, set)) else set()
    for record in invocation.events:
        event_type = record.input_summary.get("event_type")
        if event_type:
            result.add(str(event_type))
        result.add(record.stage)
    return result


def _invocation_from(value: Any) -> PipelineInvocation:
    def with_metadata_timings(invocation: PipelineInvocation) -> PipelineInvocation:
        """Preserve real stage timings supplied outside the event stream."""

        timings = invocation.metadata.get("stage_timings", {})
        events = merge_stage_timings(invocation.events, timings)
        return invocation.model_copy(update={"events": events})

    if isinstance(value, PipelineInvocation):
        return with_metadata_timings(value)
    if isinstance(value, Mapping):
        return with_metadata_timings(PipelineInvocation.model_validate(value))
    if isinstance(value, tuple) and len(value) == 2:
        events, final_result = value
        adapter = PipelineEventAdapter()
        for event in events:
            adapter.consume(event)
        adapter.consume_final(final_result)
        return with_metadata_timings(adapter.to_invocation())
    # A QueryResult-like return is accepted for simple injected fixtures.
    if hasattr(value, "sql_query"):
        adapter = PipelineEventAdapter()
        adapter.consume_final(value)
        return with_metadata_timings(adapter.to_invocation())
    raise TypeError("pipeline invoker must return PipelineInvocation or an adapter-compatible value")


def _read_only_violation(sql: str, dialect: str) -> Optional[str]:
    """Return a stable fail-closed code when SQL is not provably read-only."""

    if not sql or not sql.strip():
        return "missing_sql"
    sqlglot_dialect = {
        "postgresql": "postgres",
        "postgres": "postgres",
        "mysql": "mysql",
        "snowflake": "snowflake",
    }.get((dialect or "").lower())
    try:
        statements = [stmt for stmt in sqlglot.parse(sql, read=sqlglot_dialect) if stmt is not None]
    except Exception:  # pylint: disable=broad-exception-caught
        return "sql_parse_failed"
    if len(statements) != 1:
        return "multiple_sql_statements" if len(statements) > 1 else "sql_parse_failed"
    _sql_type, destructive = detect_destructive_operation(sql, dialect)
    if destructive:
        return "write_sql_disabled"
    return None


def _artifact_from_runner_value(case: SqlTestCase, sql: str, value: Any) -> SqlExecutionArtifact:
    if isinstance(value, SqlExecutionArtifact):
        return value
    if isinstance(value, Mapping):
        if "error_code" in value:
            return artifact_error(
                sql, str(value.get("error_code")), value.get("error_message"),
                database_id=case.database_id, dialect=case.dialect,
            )
        rows = value.get("rows", value.get("results", []))
        return artifact_from_rows(
            sql, rows or [], database_id=case.database_id, dialect=case.dialect,
            columns=value.get("columns"), truncated=bool(value.get("truncated", False)),
            execution_time_ms=float(value.get("execution_time_ms", 0.0) or 0.0),
        )
    if hasattr(value, "results"):
        rows = getattr(value, "results", []) or []
        return artifact_from_rows(
            sql, rows, database_id=case.database_id, dialect=case.dialect,
            truncated=bool(getattr(value, "truncated", False)),
            execution_time_ms=float(getattr(value, "execution_time_ms", 0.0) or 0.0),
        )
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes, bytearray)):
        return artifact_from_rows(sql, value, database_id=case.database_id, dialect=case.dialect)
    raise TypeError("SQL runner must return SqlExecutionArtifact, rows, or a result mapping")


class OnlinePipelineInvoker:
    """Thin adapter over an injected existing ``run_query`` callable."""

    def __init__(
        self,
        run_query: Callable[..., Any],
        *,
        db: Any = None,
        user_id: str = "evaluation",
        use_memory: bool = False,
        use_user_rules: bool = False,
    ):
        self.run_query = run_query
        self.db = db
        self.user_id = user_id
        # Evaluation must be reproducible and independent between cases.  The
        # caller can explicitly opt in when testing memory or graph rules.
        self.use_memory = bool(use_memory)
        self.use_user_rules = bool(use_user_rules)

    async def __call__(self, case: SqlTestCase) -> PipelineInvocation:
        # Keep the optional server/model module out of lightweight eval imports.
        from api.core.text2sql import ChatRequest  # pylint: disable=import-outside-toplevel

        request = ChatRequest(
            chat=[*case.chat_history, case.question],
            result=case.result_history or None,
            instructions=case.instructions,
            use_memory=self.use_memory,
            use_user_rules=self.use_user_rules,
            request_id=f"eval-{case.id}",
            conversation_id=f"eval-{case.id}",
        )
        adapter = PipelineEventAdapter(request_id=request.request_id)
        stream = self.run_query(self.user_id, case.graph_id, request, db=self.db)
        if hasattr(stream, "__aiter__"):
            async for event in stream:
                adapter.consume(event)
        else:
            for event in stream:
                adapter.consume(event)
        return adapter.to_invocation()


class EvaluationRunner:
    """Run filtered cases with bounded concurrency and per-case isolation."""

    def __init__(
        self,
        pipeline_invoker: Any = None,
        sql_runner: Any = None,
        *,
        max_concurrency: int = 4,
        label: str = "default",
        allow_writes: bool = False,
        evaluation_mode: str = "end_to_end",
    ):
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        if evaluation_mode not in {"end_to_end", "sql_only"}:
            raise ValueError("evaluation_mode must be end_to_end or sql_only")
        self.pipeline_invoker = pipeline_invoker
        self.sql_runner = sql_runner
        self.max_concurrency = max_concurrency
        self.label = label
        self.allow_writes = allow_writes
        self.evaluation_mode = evaluation_mode

    def dry_run(self, dataset: Any) -> EvaluationReport:
        """Validate case selection without invoking models or databases."""

        results = [
            EvaluationResult(
                test_case_id=case.id,
                difficulty=case.difficulty,
                passed=False,
                score=0.0,
                status="dry_run",
                issue_tags=["dry_run"],
                message="pipeline and SQL runner were not invoked",
            )
            for case in dataset.cases
        ]
        return self._report(dataset, results).finalize()

    async def run(self, dataset: Any, *, dry_run: bool = False) -> EvaluationReport:
        if dry_run:
            return self.dry_run(dataset)
        if self.pipeline_invoker is None:
            raise RuntimeError("pipeline invoker is required unless --dry-run is selected")
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def guarded(case: SqlTestCase) -> EvaluationResult:
            async with semaphore:
                try:
                    return await self._run_case(case)
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    # One malformed/failed case must not abort the batch.
                    return EvaluationResult(
                        test_case_id=case.id,
                        difficulty=case.difficulty,
                        passed=False,
                        status="error",
                        issue_tags=["case_runner_error"],
                        message=_bounded_text(str(exc), 512),
                        text2sql_passed=(
                            False if case.expected_outcome.kind == "sql" else None
                        ),
                        pipeline_end_to_end_passed=(
                            None if self.evaluation_mode == "sql_only" else False
                        ),
                    )

        results = await asyncio.gather(*(guarded(case) for case in dataset.cases))
        return self._report(dataset, list(results)).finalize()

    async def _run_case(self, case: SqlTestCase) -> EvaluationResult:  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        started = time.perf_counter()
        invocation = _invocation_from(await _invoke_target(self.pipeline_invoker, case))
        event_types = _event_types(invocation)
        expected = case.expected_outcome
        issues: list[str] = []
        for required in expected.required_event_types:
            if required not in event_types:
                issues.append(f"missing_event:{required}")
        for forbidden in expected.forbidden_event_types:
            if forbidden in event_types:
                issues.append(f"forbidden_event:{forbidden}")
        if expected.expected_error_code:
            observed = invocation.error_code
            if observed != expected.expected_error_code:
                issues.append("error_code_mismatch")

        if expected.max_replanning_rounds is not None:
            rounds = sum(1 for record in invocation.events if record.stage == "schema_reexploration")
            rounds = max(rounds, int(invocation.metadata.get("replanning_rounds", 0) or 0))
            if rounds > expected.max_replanning_rounds:
                issues.append("max_replanning_rounds_exceeded")
        if expected.max_healing_attempts is not None:
            attempts = max(
                [
                    int(record.output_summary.get("attempts", 0) or 0)
                    for record in invocation.events
                    if record.stage == "healing"
                ] or [0]
            )
            if attempts > expected.max_healing_attempts:
                issues.append("max_healing_attempts_exceeded")
        if expected.kind == "followup":
            if "followup_questions" not in event_types:
                issues.append("missing_followup_questions")
            if "query_result" in event_types:
                issues.append("unexpected_query_result")
        elif expected.kind == "rejected":
            rejected = (
                bool(invocation.error_code or invocation.error_message)
                or "error" in event_types
                or any(record.output_summary.get("allowed") is False for record in invocation.events)
            )
            if not rejected:
                issues.append("missing_rejection")
            if "query_result" in event_types:
                issues.append("unexpected_query_result")
        elif expected.kind == "error":
            if not (invocation.error_code or invocation.error_message or "error" in event_types):
                issues.append("missing_error")
        else:
            sql_issues: list[str] = []
            agent_sql = invocation.final_sql or invocation.agent_sql
            # ``sql_only`` measures generated SQL and its execution result.
            # User-facing response formatting, follow-up text, and post-SQL
            # pipeline errors are deliberately outside this gate.  The
            # default end-to-end mode retains the historical checks.
            if self.evaluation_mode == "end_to_end":
                if invocation.error_code or invocation.error_message or "error" in event_types:
                    issues.append("pipeline_error")
                if "followup_questions" in event_types:
                    issues.append("unexpected_followup")
                if "sql_governance" in event_types and any(
                    record.output_summary.get("allowed") is False for record in invocation.events
                ):
                    issues.append("unexpected_rejection")
            if not agent_sql:
                sql_issues.append("missing_final_sql")
            if not case.ground_truth_sql:
                sql_issues.append("missing_ground_truth_sql")
            if self.sql_runner is None:
                sql_issues.append("sql_runner_unconfigured")
            ground_truth_artifact = None
            agent_artifact = None
            # Post-SQL failures are deliberately excluded from this gate.  If
            # the pipeline already produced SQL, still execute it and score
            # result equivalence even when response formatting later failed.
            if not sql_issues:
                ground_truth_artifact = await self._execute_sql(case, case.ground_truth_sql or "")
                agent_artifact = await self._execute_sql(case, agent_sql or "")
                if ground_truth_artifact.error_code:
                    sql_issues.append("ground_truth_execution_error")
                if agent_artifact.error_code:
                    sql_issues.append("agent_execution_error")
                if not sql_issues:
                    equivalent = compare_artifacts(
                        agent_artifact,
                        ground_truth_artifact,
                        order_sensitive=expected.order_sensitive,
                        column_order_sensitive=expected.column_order_sensitive,
                        numeric_tolerance=expected.numeric_tolerance,
                    )
                    if not equivalent.equivalent:
                        sql_issues.append(f"result_mismatch:{equivalent.reason}")
                    if case.expected_columns and agent_artifact.columns != case.expected_columns:
                        sql_issues.append("column_mismatch")
            issues.extend(sql_issues)
            elapsed_ms = (time.perf_counter() - started) * 1000
            reported_ms = invocation.metadata.get("execution_time_ms")
            observed_ms = float(reported_ms) if isinstance(reported_ms, (int, float)) else elapsed_ms
            if expected.max_execution_time_ms is not None and observed_ms > expected.max_execution_time_ms:
                issues.append("max_execution_time_exceeded")
            return EvaluationResult(
                test_case_id=case.id,
                difficulty=case.difficulty,
                passed=not issues,
                score=1.0 if not issues else 0.0,
                status="passed" if not issues else "failed",
                issue_tags=sorted(set(issues)),
                agent_sql=agent_sql,
                final_sql=invocation.final_sql,
                ground_truth_artifact=ground_truth_artifact,
                agent_artifact=agent_artifact,
                trace=invocation.events,
                metrics={"runner_elapsed_ms": elapsed_ms},
                message=None if not issues else "; ".join(sorted(set(issues))),
                text2sql_passed=not sql_issues,
                pipeline_end_to_end_passed=(
                    None if self.evaluation_mode == "sql_only" else not issues
                ),
            )

        elapsed_ms = (time.perf_counter() - started) * 1000
        reported_ms = invocation.metadata.get("execution_time_ms")
        observed_ms = float(reported_ms) if isinstance(reported_ms, (int, float)) else elapsed_ms
        if expected.max_execution_time_ms is not None and observed_ms > expected.max_execution_time_ms:
            issues.append("max_execution_time_exceeded")
        return EvaluationResult(
            test_case_id=case.id,
            difficulty=case.difficulty,
            passed=not issues,
            score=1.0 if not issues else 0.0,
            status="passed" if not issues else "failed",
            issue_tags=sorted(set(issues)),
            agent_sql=invocation.agent_sql,
            final_sql=invocation.final_sql,
            trace=invocation.events,
            metrics={"runner_elapsed_ms": elapsed_ms},
            message=None if not issues else "; ".join(sorted(set(issues))),
            pipeline_end_to_end_passed=(
                None if self.evaluation_mode == "sql_only" else not issues
            ),
        )

    async def _execute_sql(self, case: SqlTestCase, sql: str) -> SqlExecutionArtifact:
        if not self.allow_writes:
            violation = _read_only_violation(sql, case.dialect)
            if violation:
                return artifact_error(
                    sql, violation,
                    "SQL was not executed because the default evaluator is read-only",
                    database_id=case.database_id, dialect=case.dialect,
                )
        try:
            value = await _invoke_target(self.sql_runner, case, sql)
            return _artifact_from_runner_value(case, sql, value)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return artifact_error(
                sql, "sql_runner_error", str(exc),
                database_id=case.database_id, dialect=case.dialect,
            )

    def _report(self, dataset: Any, results: list[EvaluationResult]) -> EvaluationReport:
        metadata = getattr(dataset, "metadata", None)
        return EvaluationReport(
            dataset_name=getattr(metadata, "name", None),
            dataset_version=getattr(metadata, "version", None),
            dataset_owner=getattr(metadata, "owner", None),
            runner_label=self.label,
            evaluation_mode=self.evaluation_mode,
            results=results,
        )


__all__ = ["EvaluationRunner", "OnlinePipelineInvoker", "PipelineInvoker", "SqlRunner"]
