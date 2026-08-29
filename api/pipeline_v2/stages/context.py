"""Business stages for the database/relevancy/retrieval/memory front half."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
from dataclasses import replace
import inspect
import math
import re
from typing import Any, Callable, Iterable, Mapping, Optional

from api.config import Config
from api.observability import QueryExecutionContext
from api.observability.provider import safe_record_event

from ..diagnostics import safe_error_diagnostics

from ..delivery import DeliveryEvent, DeliveryEventSink
from ..models import (
    DatabaseContext,
    PipelineError,
    QueryInput,
    RetrievedContext,
    StageResult,
    TableContext,
)
from api.retrieval.schema_fallback import (
    SchemaFallbackResult,
    fetch_schema_fallback,
)
from ..state import PipelineState, _safe_text, _safe_value


def _target_callable(target: Any, method_names: tuple[str, ...] = ()) -> Callable[..., Any]:
    for name in method_names:
        callback = getattr(target, name, None)
        if callable(callback):
            return callback
    if callable(target):
        return target
    raise TypeError("injected stage dependency is not callable")


def _call_arguments(
    target: Callable[..., Any],
    values: Mapping[str, Any],
    fallback: Iterable[Any],
) -> tuple[list[Any], dict[str, Any]]:
    """Bind injected dependencies without shifting across optional parameters.

    ``fallback`` is aligned to the inspected parameter order.  Parameters that
    can be passed by name are always emitted as keyword arguments; otherwise a
    later named option (for example ``return_evidence``) could slide into an
    earlier omitted option (for example ``descriptions``).
    """

    try:
        parameters = [
            parameter for parameter in inspect.signature(target).parameters.values()
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
        ]
    except (TypeError, ValueError):
        parameters = []
    fallback_values = list(fallback)
    if not parameters:
        return fallback_values, {}
    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    for parameter_index, parameter in enumerate(parameters):
        if parameter.name in values:
            value = values[parameter.name]
        elif parameter_index < len(fallback_values):
            value = fallback_values[parameter_index]
        elif parameter.default is not inspect.Parameter.empty:
            continue
        else:
            raise TypeError("injected dependency signature is unsupported")
        if parameter.kind == inspect.Parameter.POSITIONAL_ONLY:
            args.append(value)
        else:
            kwargs[parameter.name] = value
    return args, kwargs


async def _invoke(
    target: Any,
    values: Mapping[str, Any],
    fallback: Iterable[Any],
    *,
    methods: tuple[str, ...] = (),
) -> Any:
    callback = _target_callable(target, methods)
    args, kwargs = _call_arguments(callback, values, fallback)
    is_async = inspect.iscoroutinefunction(callback) or inspect.iscoroutinefunction(
        getattr(callback, "__call__", None),
    )
    result = callback(*args, **kwargs) if is_async else await asyncio.to_thread(
        callback, *args, **kwargs,
    )
    if inspect.isawaitable(result):
        return await result
    return result


async def _with_timeout(operation: Any, timeout_seconds: Optional[float]) -> Any:
    if timeout_seconds is None:
        return await operation
    return await asyncio.wait_for(operation, timeout_seconds)


def _error(
    code: str,
    stage: str,
    message: str,
    *,
    retryable: bool = False,
    cause: Optional[BaseException] = None,
) -> PipelineError:
    return PipelineError(
        code=code,
        stage=stage,
        retryable=retryable,
        public_message=message,
        cause=cause,
    )


def _error_payload(error: PipelineError) -> dict[str, Any]:
    """Build a client/trace-safe error event without exception messages."""

    return {
        "error_code": error.code,
        "message": error.public_message,
        **safe_error_diagnostics(error),
    }


def _state_value(value: Any) -> Optional[PipelineState]:
    if isinstance(value, PipelineState):
        return value
    if isinstance(value, QueryInput):
        return PipelineState(value)
    return None


async def _emit_delivery(  # pylint: disable=too-many-arguments
    sink: Optional[DeliveryEventSink],
    context: QueryExecutionContext,
    event_type: str,
    stage: str,
    payload: Optional[Mapping[str, Any]] = None,
    *,
    final_response: bool = False,
) -> None:
    if sink is None:
        return
    event = DeliveryEvent.create(
        event_type,
        stage,
        context.request_id,
        payload,
        final_response=final_response,
    )
    try:
        await sink.emit(event)
    except asyncio.CancelledError:  # pylint: disable=try-except-raise
        raise
    except Exception:  # pylint: disable=broad-exception-caught
        context.trace.add_warning("delivery_sink_failed")


async def _release_bundle(
    factory: Any,
    bundle: Any,
    context: QueryExecutionContext,
) -> None:
    if bundle is None:
        return
    release = getattr(factory, "release", None)
    if not callable(release):
        return
    try:
        result = release(bundle)
        if inspect.isawaitable(result):
            await result
    except Exception:  # pylint: disable=broad-exception-caught
        context.trace.add_warning("database_capability_release_failed")


def _database_description(raw: Any) -> tuple[str, Optional[str]]:
    if isinstance(raw, Mapping):
        description = raw.get("description", raw.get("db_description", ""))
        url = raw.get("url", raw.get("db_url"))
        return _safe_text(description), url if isinstance(url, str) else None
    if isinstance(raw, (tuple, list)) and len(raw) >= 2:
        description, url = raw[0], raw[1]
        return _safe_text(description), url if isinstance(url, str) else None
    raise ValueError("database description dependency returned an invalid result")


class DatabaseContextStage:
    """Resolve graph/database capability and construct a safe state context."""

    name = "database_context"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        graph_resolver: Any,
        db_description_loader: Any,
        capability_factory: Any,
        *,
        user_rules_loader: Optional[Any] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self.graph_resolver = graph_resolver
        self.db_description_loader = db_description_loader
        self.capability_factory = capability_factory
        self.user_rules_loader = user_rules_loader
        self.delivery_sink = delivery_sink
        self.timeout_seconds = timeout_seconds

    async def run(  # pylint: disable=too-many-locals
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Database context input is invalid"),
                stage=self.name,
            )
        await _emit_delivery(
            self.delivery_sink, context, "reasoning_step", self.name,
            {"message": "Step 1: Analyzing user query and generating SQL..."},
        )
        bundle = None
        try:
            query = state.query_input
            namespaced = await _with_timeout(
                _invoke(
                    self.graph_resolver,
                    {"user_id": query.user_id, "graph_id": query.graph_id, "state": state},
                    (query.user_id, query.graph_id),
                ),
                self.timeout_seconds,
            )
            if not isinstance(namespaced, str) or not namespaced.strip():
                raise ValueError("graph resolver returned an empty graph")
            raw_description = await _with_timeout(
                _invoke(
                    self.db_description_loader,
                    {"graph_id": namespaced, "namespaced_graph_id": namespaced, "state": state},
                    (namespaced,),
                ),
                self.timeout_seconds,
            )
            description, url = _database_description(raw_description)
            if not url or not url.strip() or "No URL available" in url:
                raise ValueError("database connection URL is unavailable")
            bundle = await _with_timeout(
                _invoke(
                    self.capability_factory,
                    {"url": url, "read_only": True},
                    (url,),
                    methods=("create",),
                ),
                self.timeout_seconds,
            )
            if bundle is None or not getattr(bundle, "connection_ref", None):
                raise ValueError("database capability is unavailable")
            user_rules = None
            if query.use_user_rules and self.user_rules_loader is not None:
                user_rules = await _with_timeout(
                    _invoke(
                        self.user_rules_loader,
                        {"graph_id": namespaced, "namespaced_graph_id": namespaced, "state": state},
                        (namespaced,),
                    ),
                    self.timeout_seconds,
                )
            dialect = getattr(getattr(bundle, "dialect", None), "database_type", None)
            database = DatabaseContext(
                database_id=query.database_id or query.graph_id,
                database_type=_safe_text(getattr(bundle, "database_type", ""), 64),
                connection_ref=_safe_text(bundle.connection_ref, 256),
                capabilities=("sql_runner",),
                dialect=_safe_text(dialect, 64) if dialect else None,
                db_description=description,
                user_rules=_safe_text(user_rules) if user_rules else None,
            )
            next_state = state.evolve(
                namespaced_graph_id=namespaced,
                database_context=database,
                capability_bundle=bundle,
                capability_release=getattr(self.capability_factory, "release", None),
            )
            context.namespaced_graph_id = namespaced
            context.database_type = database.database_type
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": "Step 1a: Database context loaded"},
            )
            return StageResult.success(next_state, stage=self.name)
        except asyncio.CancelledError:
            await _release_bundle(self.capability_factory, bundle, context)
            raise
        except asyncio.TimeoutError as exc:
            await _release_bundle(self.capability_factory, bundle, context)
            error = _error(
                "database_context_timeout", self.name,
                "Database context loading timed out", retryable=True, cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.timed_out(stage=self.name, error=error)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            await _release_bundle(self.capability_factory, bundle, context)
            error = _error(
                "database_context_failed", self.name,
                "Database context could not be loaded", cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)

    async def release(self, state: PipelineState, context: QueryExecutionContext) -> None:
        """Explicitly release a successful state's capability owner."""

        try:
            await state.release_runtime()
        except Exception:  # pylint: disable=broad-exception-caught
            context.trace.add_warning("database_capability_release_failed")


class RelevancyStage:
    """Classify whether the request is actionable for the selected database."""

    name = "relevancy"

    def __init__(
        self,
        checker: Any,
        *,
        timeout_seconds: Optional[float] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        self.checker = checker
        self.timeout_seconds = timeout_seconds
        self.delivery_sink = delivery_sink

    @staticmethod
    def _normalize(result: Any) -> dict[str, Any]:
        if isinstance(result, Mapping):
            return dict(result)
        if isinstance(result, bool):
            return {"status": "On-topic" if result else "Off-topic", "reason": ""}
        status = getattr(result, "status", None)
        reason = getattr(result, "reason", "")
        suggestions = getattr(result, "suggestions", [])
        if status is not None:
            return {"status": status, "reason": reason, "suggestions": suggestions}
        raise ValueError("relevancy dependency returned an invalid result")

    async def run(  # pylint: disable=too-many-locals,too-many-branches
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Relevancy input is invalid"),
                stage=self.name,
            )
        query = state.query_input
        try:
            result = await _with_timeout(
                _invoke(
                    self.checker,
                    {
                        "question": query.question,
                        "user_question": query.question,
                        "database_context": state.database_context,
                        "db_description": state.database_context.db_description
                        if state.database_context else None,
                        "state": state,
                    },
                    (query.question, state.database_context.db_description
                     if state.database_context else ""),
                ),
                self.timeout_seconds,
            )
            normalized = self._normalize(result)
            status = str(normalized.get("status", "")).strip().lower().replace("_", "-")
            reason = _safe_text(normalized.get("reason", ""))
            safe_result = _safe_value(normalized)
            if status in ("on-topic", "on topic"):
                degraded = reason.lower().startswith("degraded/fail-open")
                next_state = state.evolve(relevancy_result=safe_result)
                if degraded:
                    context.trace.add_warning("relevancy_degraded_fail_open")
                await _emit_delivery(
                    self.delivery_sink, context, "reasoning_step", self.name,
                    {
                        "message": (
                            "Step 1b: Relevancy unavailable; continuing with SQL analysis"
                            if degraded else "Step 1b: Query intent validated"
                        ),
                        "degraded": degraded,
                    },
                )
                return StageResult.success(
                    next_state,
                    stage=self.name,
                    metadata={"degraded": degraded, "fail_open": degraded},
                )
            suggestions = normalized.get("suggestions", [])
            message = "Off topic question: " + (reason or "The request is not database-related")
            await _emit_delivery(
                self.delivery_sink, context, "followup_questions", self.name,
                {"message": message, "suggestions": suggestions}, final_response=True,
            )
            return StageResult.rejected(reason=reason or "off_topic", stage=self.name)
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except asyncio.TimeoutError as exc:
            error = _error(
                "relevancy_timeout", self.name,
                "Relevancy check timed out", retryable=True, cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": "Step 1b: Relevancy check failed"},
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error), final_response=True,
            )
            return StageResult.timed_out(stage=self.name, error=error)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            error = _error(
                "relevancy_failed", self.name,
                "Relevancy check failed", cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": "Step 1b: Relevancy check failed"},
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error), final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)


def _table_context(row: Any) -> TableContext:
    if isinstance(row, TableContext):
        return row
    if isinstance(row, Mapping):
        name = row.get("name", row.get("table_name"))
        description = row.get("description", "")
        columns_raw = row.get("columns", [])
        if isinstance(columns_raw, Mapping):
            columns = tuple(str(item) for item in columns_raw)
        else:
            columns = tuple(
                str(item.get("name", item.get("columnName", "")))
                if isinstance(item, Mapping) else str(item)
                for item in columns_raw or ()
            )
        if not name:
            raise ValueError("schema table has no name")
        return TableContext(str(name), columns, _safe_text(description))
    if isinstance(row, (list, tuple)) and row:
        name = row[0]
        description = row[1] if len(row) > 1 else ""
        columns_raw = row[3] if len(row) > 3 else []
        columns = tuple(
            str(item.get("name", item.get("columnName", "")))
            if isinstance(item, Mapping) else str(item)
            for item in columns_raw or ()
        )
        return TableContext(str(name), columns, _safe_text(description))
    raise ValueError("schema finder returned an invalid table")


def _safe_schema_table_names(rows: Iterable[Any], *, limit: int = 32) -> list[str]:
    """Return bounded table identifiers for schema retrieval diagnostics."""

    names: list[str] = []
    for row in rows:
        if isinstance(row, Mapping):
            name = row.get("name", row.get("table_name", row.get("table")))
        elif isinstance(row, (list, tuple)) and row:
            name = row[0]
        else:
            name = getattr(row, "table_name", getattr(row, "name", None))
        if not name:
            continue
        safe_name = _safe_text(name, 128)
        if safe_name and safe_name not in names:
            names.append(safe_name)
        if len(names) >= limit:
            break
    return names


def _safe_schema_column_refs(rows: Iterable[Any], *, limit: int = 128) -> list[str]:
    """Return bounded table.column identifiers from the delivered schema."""

    refs: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if isinstance(row, Mapping):
            table = row.get("name", row.get("table_name", row.get("table")))
            columns = row.get("columns", ())
        elif isinstance(row, (list, tuple)):
            table = row[0] if row else None
            columns = row[3] if len(row) > 3 else ()
        else:
            table = getattr(row, "table_name", getattr(row, "name", None))
            columns = getattr(row, "columns", ())
        table_name = _safe_text(table, 96).strip()
        if not table_name:
            continue
        for column in columns or ():
            if isinstance(column, Mapping):
                column = column.get("name", column.get("columnName"))
            column_name = _safe_text(column, 96).strip()
            if (
                not re.fullmatch(r"[A-Za-z0-9_$-]{1,96}", table_name)
                or not re.fullmatch(r"[A-Za-z0-9_$-]{1,96}", column_name)
            ):
                continue
            ref = f"{table_name}.{column_name}"
            key = ref.casefold()
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
            if len(refs) >= limit:
                return refs
    return refs


def _safe_summary_column_refs(value: Any, *, limit: int = 128) -> list[str]:
    """Sanitize column refs supplied by a retriever's safe metadata."""

    if isinstance(value, Mapping):
        values: list[Any] = []
        for table, columns in list(value.items())[:limit]:
            if isinstance(columns, str):
                columns = [columns]
            values.extend(
                f"{table}.{column}" for column in (columns or ())
            )
    elif isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return []
    refs: list[str] = []
    seen: set[str] = set()
    for item in values[:limit]:
        ref = _safe_text(item, 192).strip()
        if (
            not ref or ref.casefold() in seen or "\r" in ref or "\n" in ref
            or any(char in ref for char in ";()[]{}=`")
            or not re.fullmatch(
                r"[A-Za-z0-9_$-]{1,96}\.[A-Za-z0-9_$-]{1,96}", ref,
            )
        ):
            continue
        seen.add(ref.casefold())
        refs.append(ref)
    return refs


def _schema_retrieval_payload(
    tables: list[Any],
    summary: Mapping[str, Any],
    *,
    source: str,
) -> dict[str, Any]:
    """Build a bounded initial/fallback schema observation."""

    table_names = _safe_schema_table_names(tables)
    candidate_counts = summary.get("candidate_counts", {})
    seed_count = 0
    if isinstance(candidate_counts, Mapping):
        for key, value in candidate_counts.items():
            if str(key) not in {
                "table_vector", "column_parent", "raw_query",
                "raw_query_column", "replan_table", "replan_column",
            }:
                continue
            try:
                seed_count += max(0, int(value))
            except (TypeError, ValueError):
                continue
    if not seed_count:
        seed_count = len(table_names)
    fingerprint = summary.get("schema_fingerprint")
    returned_column_refs = _safe_schema_column_refs(tables)
    matched_column_refs = _safe_summary_column_refs(
        summary.get("matched_column_refs") or []
    )
    protected_column_refs = _safe_summary_column_refs(
        summary.get("protected_column_refs") or summary.get("protected_columns_by_table") or []
    )
    dropped_protected_column_refs = _safe_summary_column_refs(
        summary.get("dropped_protected_column_refs") or []
    )
    duration_ms = summary.get("duration_ms")
    safe_duration_ms: Optional[float] = None
    try:
        # Retrieval providers expose this value through ``safe_metadata``.
        # Keep it numeric, finite, non-negative and bounded before it crosses
        # either observability or the public Step 1c delivery boundary.
        if not isinstance(duration_ms, bool):
            parsed_duration = float(duration_ms)
            if math.isfinite(parsed_duration) and parsed_duration >= 0:
                safe_duration_ms = min(round(parsed_duration, 3), 86_400_000.0)
    except (TypeError, ValueError, OverflowError):
        safe_duration_ms = None
    payload = {
        "source": _safe_text(source, 64),
        "round": 0,
        "description_count": 0,
        "seed_count": min(seed_count, 10_000),
        "returned_table_count": len(tables),
        "new_table_count": len(tables),
        "num_new_tables": len(tables),
        "total_table_count": len(tables),
        "initial_schema_table_names": list(table_names),
        "final_schema_table_names": list(table_names),
        "returned_table_names": list(table_names),
        "new_table_names": list(table_names),
        "candidate_table_names": list(table_names),
        "initial_schema_column_refs": returned_column_refs,
        "final_schema_column_refs": returned_column_refs,
        "returned_column_refs": returned_column_refs,
        "matched_column_refs": list(matched_column_refs)[:128],
        "protected_column_refs": list(protected_column_refs)[:128],
        "dropped_protected_column_refs": list(dropped_protected_column_refs)[:128],
        "schema_fingerprint": _safe_text(fingerprint, 64) if fingerprint else "",
        "schema_fingerprint_changed": (
            bool(summary.get("schema_fingerprint_changed"))
            if isinstance(summary.get("schema_fingerprint_changed"), bool)
            else bool(table_names)
        ),
        "duration_ms": safe_duration_ms,
        "retrieval_version": _safe_text(summary.get("retrieval_version"), 64)
        if summary.get("retrieval_version") else None,
        "is_sql_translatable": None,
        "termination_reason": None,
    }
    return {key: value for key, value in payload.items() if value is not None}


class SchemaMetricRetrievalStage:
    """Retrieve schema and optional metrics concurrently."""

    name = "schema_retrieval"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        schema_finder: Any,
        metric_finder: Optional[Any] = None,
        metric_formatter: Optional[Any] = None,
        *,
        metrics_enabled: bool = False,
        timeout_seconds: Optional[float] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
        schema_fallback: Optional[Any] = None,
        fallback_enabled: Optional[bool] = None,
    ):
        self.schema_finder = schema_finder
        self.metric_finder = metric_finder
        self.metric_formatter = metric_formatter
        self.metrics_enabled = metrics_enabled
        self.timeout_seconds = timeout_seconds
        self.delivery_sink = delivery_sink
        self.schema_fallback = schema_fallback
        self.fallback_enabled = (
            bool(getattr(Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False))
            if fallback_enabled is None else bool(fallback_enabled)
        )

    @staticmethod
    def _unpack(raw_tables: Any) -> tuple[list[Any], dict[str, Any]]:
        """Unpack normal retriever output without retaining raw provider data."""

        retrieval_summary: dict[str, Any] = {}
        if hasattr(raw_tables, "tables"):
            summary_method = getattr(raw_tables, "safe_metadata", None)
            if callable(summary_method):
                summary = summary_method()
                if isinstance(summary, Mapping):
                    retrieval_summary = dict(summary)
            tables_raw = list(getattr(raw_tables, "tables", ()) or ())
        else:
            tables_raw = list(raw_tables or ())
        return tables_raw, retrieval_summary

    @staticmethod
    def _has_columns(tables: Iterable[TableContext]) -> bool:
        return any(bool(table.columns) for table in tables)

    @staticmethod
    def _fallback_payload(
        result: SchemaFallbackResult,
        *,
        reason: str,
    ) -> dict[str, Any]:
        """Return an allow-listed, SQL/credential-free fallback event."""

        return {
            "reason": reason if reason in {
                "provider_error", "empty_result", "timeout", "context_fanout_timeout",
            }
            else "provider_error",
            "method": result.method[:64],
            "status": "success",
            "table_count": result.table_count,
            "column_count": result.column_count,
            "truncated": bool(result.truncated),
        }

    async def _fallback(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        *,
        reason: str,
    ) -> Optional[SchemaFallbackResult]:
        if not self.fallback_enabled:
            return None
        try:
            return await fetch_schema_fallback(
                state,
                provider=self.schema_fallback,
                timeout_seconds=self.timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - fallback boundary is defensive
            context.trace.add_warning("schema_fallback_failed")
            return None

    async def recover(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        *,
        reason: str = "context_fanout_timeout",
    ) -> Optional[StageResult[PipelineState]]:
        """Recover schema after a fan-out deadline without rerunning retrieval."""

        fallback = await self._fallback(context, state, reason=reason)
        if fallback is None:
            return None
        return await self._success(
            context,
            state,
            [],
            None,
            fallback_result=fallback,
            fallback_reason=reason,
            require_columns=True,
        )

    async def _success(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        raw_tables: Any,
        metrics: Any,
        *,
        fallback_result: Optional[SchemaFallbackResult] = None,
        fallback_reason: Optional[str] = None,
        require_columns: bool = False,
    ) -> Optional[StageResult[PipelineState]]:
        """Build the normal stage state from either ranked or fallback rows."""

        if fallback_result is not None:
            tables_raw = list(fallback_result.tables)
            retrieval_summary = {
                "retrieval_version": "schema_fallback",
                "fallback": True,
                "fallback_method": fallback_result.method,
                "fallback_reason": fallback_reason or "provider_error",
                "truncated": bool(fallback_result.truncated),
            }
        else:
            tables_raw, retrieval_summary = self._unpack(raw_tables)
        tables = tuple(_table_context(row) for row in tables_raw)
        if not tables or (
            (require_columns or fallback_result is not None)
            and not self._has_columns(tables)
        ):
            return None
        metric_context = None
        if self.metrics_enabled and metrics is not None:
            formatted = metrics
            if self.metric_formatter is not None:
                formatted = await _invoke(
                    self.metric_formatter,
                    {"metrics": metrics, "state": state},
                    (metrics,),
                )
            metric_context = _safe_text(formatted) if formatted else None
        retrieved = RetrievedContext(
            tables=tables,
            retrieval_source=(
                "database_metadata_fallback" if fallback_result is not None
                else "schema_index"
            ),
            metric_context=metric_context,
            memory_context=state.memory_context,
        )
        next_state = state.evolve(
            retrieved_context=retrieved,
            raw_schema_tables=tuple(tables_raw),
            retrieval_summary=retrieval_summary,
            metric_context=metric_context,
        )
        if fallback_result is not None:
            payload = self._fallback_payload(
                fallback_result, reason=fallback_reason or "provider_error",
            )
            trace_fallbacks = context.trace.metadata.setdefault("schema_fallbacks", [])
            if isinstance(trace_fallbacks, list):
                trace_fallbacks.append(dict(payload))
                context.trace.record_metric(
                    "schema_fallback_count", float(len(trace_fallbacks)),
                )
            safe_record_event(context, "schema_fallback", payload)
            await _emit_delivery(
                self.delivery_sink, context, "schema_fallback", self.name, payload,
            )
        # The schema that follows this event is the exact bounded snapshot
        # passed to Analysis.  Keep table identifiers/counts only; descriptions
        # and column values remain inside the request state and never enter
        # this diagnostic payload.
        retrieval_payload = _schema_retrieval_payload(
            tables_raw,
            retrieval_summary,
            source="fallback" if fallback_result is not None else "initial_schema",
        )
        safe_record_event(context, "schema_retrieval", retrieval_payload)
        # ``schema_retrieval`` is an internal provider event.  The public
        # delivery stream historically exposed only the reasoning step here;
        # keep that event sequence stable while carrying the new bounded
        # retrieval diagnostics on the existing Step 1c event.  ``round`` and
        # ``num_new_tables`` belong to the internal/replanning event schema;
        # keeping them out of this public payload avoids changing the legacy
        # event contract while the complete diagnostic record remains in the
        # provider trace above.
        public_retrieval_payload = {
            key: value for key, value in retrieval_payload.items()
            if key not in {"round", "num_new_tables", "new_tables"}
        }
        await _emit_delivery(
            self.delivery_sink, context, "reasoning_step", self.name,
            {
                "message": f"Step 1c: Retrieved {len(tables)} relevant schema table(s)",
                "table_count": len(tables),
                "metrics_enabled": self.metrics_enabled,
                "degraded": fallback_result is not None,
                **public_retrieval_payload,
            },
        )
        metadata = {
            "table_count": len(tables),
            "retrieval_version": retrieval_summary.get("retrieval_version", "legacy"),
            "candidate_counts": retrieval_summary.get("candidate_counts", {}),
            "selected_counts": retrieval_summary.get("selected_counts", {}),
            "truncated": bool(retrieval_summary.get("truncated", False)),
        }
        if fallback_result is not None:
            metadata.update({
                "schema_fallback": True,
                "fallback_method": fallback_result.method,
                "fallback_reason": fallback_reason or "provider_error",
                "fallback_table_count": fallback_result.table_count,
                "fallback_column_count": fallback_result.column_count,
            })
        return StageResult.success(next_state, stage=self.name, metadata=metadata)

    async def _schema(self, state: PipelineState) -> Any:
        query = state.query_input
        history = tuple(query.chat_history) + (query.question,)
        return await _with_timeout(
            _invoke(
                self.schema_finder,
                {
                    "graph_id": state.namespaced_graph_id,
                    "namespaced_graph_id": state.namespaced_graph_id,
                    "queries_history": history,
                    "question_history": history,
                    "db_description": state.database_context.db_description
                    if state.database_context else None,
                    "return_evidence": True,
                    "state": state,
                },
                (state.namespaced_graph_id, list(history),
                 state.database_context.db_description if state.database_context else None),
            ),
            self.timeout_seconds,
        )

    async def _metrics(self, state: PipelineState) -> Any:
        query = state.query_input
        return await _with_timeout(
            _invoke(
                self.metric_finder,
                {
                    "graph_id": state.namespaced_graph_id,
                    "namespaced_graph_id": state.namespaced_graph_id,
                    "query": query.question,
                    "question": query.question,
                    "state": state,
                },
                (state.namespaced_graph_id, query.question),
            ),
            self.timeout_seconds,
        )

    async def run(  # pylint: disable=too-many-locals,too-many-branches
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Schema retrieval input is invalid"),
                stage=self.name,
            )
        if self.metrics_enabled and self.metric_finder is None:
            error = _error("metric_dependency_missing", self.name, "Metric retrieval is unavailable")
            return StageResult.failed(error=error, stage=self.name)
        schema_task = asyncio.create_task(self._schema(state))
        metric_task = asyncio.create_task(self._metrics(state)) if self.metrics_enabled else None
        try:
            if metric_task is None:
                raw_tables = await schema_task
                metrics = None
            else:
                raw_tables, metrics = await asyncio.gather(schema_task, metric_task)
            result = await self._success(
                context, state, raw_tables, metrics,
                require_columns=self.fallback_enabled,
            )
            if result is not None:
                return result
            fallback = await self._fallback(
                context, state, reason="empty_result",
            )
            if fallback is not None:
                result = await self._success(
                    context, state, raw_tables, metrics,
                    fallback_result=fallback, fallback_reason="empty_result",
                )
                if result is not None:
                    return result
            error = _error(
                "schema_retrieval_empty",
                self.name,
                "No database schema could be retrieved",
            )
            await _emit_delivery(
                self.delivery_sink,
                context,
                "error",
                self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            for task in (schema_task, metric_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(schema_task, *(task for task in (metric_task,) if task), return_exceptions=True)
            raise
        except asyncio.TimeoutError as exc:
            for task in (schema_task, metric_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(schema_task, *(task for task in (metric_task,) if task), return_exceptions=True)
            fallback = await self._fallback(
                context, state, reason="timeout",
            )
            if fallback is not None:
                result = await self._success(
                    context, state, [], None,
                    fallback_result=fallback, fallback_reason="timeout",
                )
                if result is not None:
                    return result
            error = _error(
                "schema_retrieval_timeout", self.name,
                "Schema or metric retrieval timed out", retryable=True, cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error), final_response=True,
            )
            return StageResult.timed_out(stage=self.name, error=error)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            for task in (schema_task, metric_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(schema_task, *(task for task in (metric_task,) if task), return_exceptions=True)
            fallback = await self._fallback(
                context, state, reason="provider_error",
            )
            if fallback is not None:
                result = await self._success(
                    context, state, [], None,
                    fallback_result=fallback, fallback_reason="provider_error",
                )
                if result is not None:
                    return result
            error = _error(
                "schema_retrieval_failed", self.name,
                "Schema or metric retrieval failed", cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error), final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)


class MemoryContextStage:
    """Load optional memory and degrade to an empty context on failure."""

    name = "memory"

    def __init__(
        self,
        memory_factory: Any,
        *,
        validated_memory: Any = None,
        timeout_seconds: Optional[float] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        self.memory_factory = memory_factory
        # This is an explicitly injected P1-D adapter.  It is separate from
        # MemoryTool because the latter intentionally contains failed/query
        # history and is not a safe few-shot example source.
        self.validated_memory = validated_memory
        self.timeout_seconds = timeout_seconds
        self.delivery_sink = delivery_sink

    async def _load_validated_examples(self, state: PipelineState) -> str:
        """Load a bounded verified-example block without weakening memory.

        A validated-memory failure is advisory: ordinary conversational memory
        remains available and the request proceeds without examples.  The
        schema fingerprint comes from retrieval metadata when available and is
        otherwise derived from the bounded raw schema snapshot.
        """

        provider = self.validated_memory
        if provider is None or not bool(getattr(provider, "enabled", True)):
            return ""
        try:
            from api.memory.validated_memory import schema_fingerprint_from_tables

            summary = state.retrieval_summary
            fingerprint = ""
            if isinstance(summary, Mapping):
                fingerprint = str(summary.get("schema_fingerprint") or "")
            if not fingerprint:
                fingerprint = schema_fingerprint_from_tables(state.raw_schema_tables)
            if not fingerprint:
                return ""
            recall = getattr(provider, "recall", None)
            if not callable(recall):
                return ""
            records = await _with_timeout(
                _invoke(
                    recall,
                    {
                        "scope_id": state.namespaced_graph_id,
                        "graph_id": state.namespaced_graph_id,
                        "schema_fingerprint": fingerprint,
                        "question_pattern": state.query_input.question,
                        "query": state.query_input.question,
                        "semantic_intent": None,
                        "limit": None,
                    },
                    (state.namespaced_graph_id, fingerprint, state.query_input.question),
                ),
                self.timeout_seconds,
            )
            if isinstance(records, str):
                return records[:8000]
            renderer = getattr(provider, "render_prompt", None)
            if not callable(renderer):
                return ""
            rendered = await _invoke(renderer, {"records": records}, (records,))
            return _safe_text(rendered, 8000) if rendered else ""
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            # P1-D is optional and must never make ordinary memory fail closed.
            return ""

    async def _load(self, state: PipelineState) -> tuple[Any, Optional[str]]:
        query = state.query_input
        tool = await _with_timeout(
            _invoke(
                self.memory_factory,
                {
                    "user_id": query.user_id,
                    "graph_id": state.namespaced_graph_id,
                    "namespaced_graph_id": state.namespaced_graph_id,
                    "state": state,
                },
                (query.user_id, state.namespaced_graph_id),
                methods=("create",),
            ),
            self.timeout_seconds,
        )
        if tool is None:
            return None, None
        search = getattr(tool, "search_memories", None)
        if not callable(search):
            return tool, None
        memory = await _with_timeout(
            _invoke(search, {"query": query.question, "question": query.question}, (query.question,)),
            self.timeout_seconds,
        )
        validated = await self._load_validated_examples(state)
        memory_text = _safe_text(memory) if memory else ""
        if validated:
            memory_text = f"{memory_text}\n\n{validated}" if memory_text else validated
        return tool, memory_text or None

    async def run(self, context: QueryExecutionContext, value: Any) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Memory context input is invalid"),
                stage=self.name,
            )
        if not state.query_input.use_memory:
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {"message": "Step 1d: Generating SQL from the selected schema"},
            )
            return StageResult.skipped("memory_disabled", stage=self.name)
        try:
            tool, memory = await self._load(state)
            retrieved = replace(state.retrieved_context, memory_context=memory)
            next_state = state.evolve(
                memory_context=memory,
                retrieved_context=retrieved,
                memory_tool=tool,
            )
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {
                    "message": "Step 1d: Generating SQL from the selected schema",
                    "degraded": not bool(memory),
                },
            )
            return StageResult.success(
                next_state,
                stage=self.name,
                metadata={"degraded": not bool(memory)},
            )
        except asyncio.CancelledError:
            await state.release_runtime()
            raise
        except (asyncio.TimeoutError, TimeoutError):
            retrieved = replace(state.retrieved_context, memory_context=None)
            next_state = state.evolve(memory_context=None, retrieved_context=retrieved, memory_tool=None)
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {
                    "message": "Step 1d: Generating SQL from the selected schema",
                    "degraded": True,
                    "reason": "memory_timeout",
                },
            )
            return StageResult.success(
                next_state, stage=self.name,
                metadata={"degraded": True, "reason": "memory_timeout"},
            )
        except Exception:  # pylint: disable=broad-exception-caught
            retrieved = replace(state.retrieved_context, memory_context=None)
            next_state = state.evolve(memory_context=None, retrieved_context=retrieved, memory_tool=None)
            await _emit_delivery(
                self.delivery_sink, context, "reasoning_step", self.name,
                {
                    "message": "Step 1d: Generating SQL from the selected schema",
                    "degraded": True,
                    "reason": "memory_unavailable",
                },
            )
            return StageResult.success(
                next_state, stage=self.name,
                metadata={"degraded": True, "reason": "memory_unavailable"},
            )


__all__ = [
    "DatabaseContextStage",
    "MemoryContextStage",
    "RelevancyStage",
    "SchemaMetricRetrievalStage",
]
