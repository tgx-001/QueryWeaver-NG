"""带有动态重新规划循环的 Text2SQL 编排器（docs/05）。

``run_query`` 和 ``run_confirmed`` 是异步生成器，产生线上格式的
进度事件（普通字典），并以 ``_Final(QueryResult)`` 哨兵结束。
相对于 QueryWeaver 的核心改进是有界的 "分析 ⇄ 重新探索" 循环：
当 AnalysisAgent 报告 ``is_sql_translatable=False`` 并提供
通用的缺失表/列描述时，我们进行无需 LLM 的向量重搜索并
重新分析，最多 ``SCHEMA_REEXPLORATION_ROUNDS`` 次。
"""
# pylint: disable=line-too-long,trailing-whitespace,too-many-lines,cyclic-import,duplicate-code
# pylint: disable=too-many-return-statements
# Existing compatibility/cleanup boundaries intentionally catch provider and
# driver exceptions without exposing their details to clients.
# pylint: disable=broad-exception-caught,raise-missing-from

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Optional, TYPE_CHECKING, Union

from pydantic import BaseModel

from api.core.errors import InternalError, InvalidArgumentError
from api.model_errors import ModelServiceError, ModelTimeoutError
from api.core.pipeline import (
    MESSAGE_DELIMITER,
    auto_quote_sql_identifiers,
    build_destructive_confirmation_message,
    check_schema_modification,
    detect_destructive_operation,
    format_ai_response,
    get_database_type_and_loader,
    is_general_graph,
    resolve_graph_name,
    quote_identifiers_from_graph,
    sanitize_log_input,
    sanitize_query,
    save_memory_background,
    validate_and_truncate_chat,
    validate_custom_model,
)
from api.agents import AnalysisAgent, RelevancyAgent, FollowUpAgent
from api.agents.best_effort_sql import (
    BestEffortSqlError,
    BestEffortSqlGenerator,
    BestEffortSqlRequest,
    BestEffortSqlResult,
    deterministic_schema_probe,
    fallback_analysis_result,
    has_real_schema,
    known_column_names,
    known_table_names,
    read_only_question_allowed,
    schema_text_from_rows,
    validate_read_only_sql,
)
from api.agents.healer_agent import HealerAgent
from api.agents.utils import model_retry_budget_seconds
from api.config import Config
from api.core.db_resolver import resolve_stores
from api.core.result_models import QueryAnalysis, QueryMetadata, QueryResult, RefreshResult
from api.retrieval.schema_fallback import (
    SchemaFallbackResult,
    fetch_schema_from_loader,
)
from api.graph import (
    apply_schema_budget,
    find,
    get_db_description,
    get_user_rules,
    merge_table_results,
    normalize_descriptions,
)
from api.metrics import find_metrics, format_metric_context
from api.memory.scope import memory_group_id, query_memory_filter
from api.governance import (
    SqlGovernanceDecision,
    evaluate_sql_governance,
    governance_config_from_config,
)
from api.observability import (
    QueryExecutionContext,
    create_execution_context,
    current_execution_context,
)
from api.observability.provider import (
    safe_record_event,
    safe_record_stage,
    safe_start_trace,
)

if TYPE_CHECKING:
    from api.storage import Stores


async def _create_memory_tool(user_id: str, graph_id: str, db=None):
    """延迟创建 MemoryTool（``graphiti_core`` 位于 ``[server]`` 额外依赖中）。"""
    # pylint: disable=import-outside-toplevel
    from api.memory.memory_tool import MemoryTool
    return await MemoryTool.create(user_id, graph_id, stores=resolve_stores(db))


class GraphData(BaseModel):
    """图数据模型。"""
    database: str


class ChatRequest(BaseModel):
    """会话请求模型。"""
    chat: list[str]
    result: list[str] | None = None
    instructions: str | None = None
    custom_api_key: str | None = None
    custom_model: str | None = None
    use_user_rules: bool = True
    use_memory: bool = True
    request_id: str | None = None
    conversation_id: str | None = None


class ConfirmRequest(BaseModel):
    """确认请求模型。"""
    sql_query: str
    confirmation: str = ""
    chat: list = []
    custom_api_key: str | None = None
    custom_model: str | None = None
    use_memory: bool = False
    request_id: str | None = None
    conversation_id: str | None = None


async def get_schema(user_id: str, graph_id: str, db=None):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """返回指定数据库 schema（命名空间化）的所有节点和边。"""
    namespaced = await resolve_graph_name(user_id, graph_id, db=db)
    stores = resolve_stores(db)

    tables_query = """
    MATCH (t:Table {graph_id: $graph_id})
    OPTIONAL MATCH (c:Column {graph_id: $graph_id})-[:BELONGS_TO]->(t)
    RETURN t.name AS table, collect({name: c.name, type: c.type}) AS columns
    """
    links_query = """
    MATCH (src_col:Column {graph_id: $graph_id})-[:BELONGS_TO]->(src_table:Table {graph_id: $graph_id}),
          (tgt_col:Column {graph_id: $graph_id})-[:BELONGS_TO]->(tgt_table:Table {graph_id: $graph_id}),
          (src_col)-[:REFERENCES]->(tgt_col)
    RETURN DISTINCT src_table.name AS source, tgt_table.name AS target
    """

    try:
        tables_res = await stores.neo4j.run(tables_query, graph_id=namespaced)
        links_res = await stores.neo4j.run(links_query, graph_id=namespaced)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.error("Error querying graph data for %s: %s", sanitize_log_input(namespaced), exc)
        raise InternalError("Failed to read graph data") from exc

    nodes = []
    for row in tables_res:
        table_name = row.get("table")
        if not table_name:
            continue
        columns = row.get("columns") or []
        normalized = []
        for col in columns:
            if not col:
                continue
            if isinstance(col, dict):
                name = col.get("name") or col.get("columnName")
                ctype = col.get("type") or col.get("dataType")
            elif isinstance(col, (list, tuple)) and len(col) >= 1:
                name = col[0]
                ctype = col[1] if len(col) > 1 else None
            else:
                name = str(col)
                ctype = None
            if not name:
                continue
            normalized.append({"name": name, "type": ctype})
        nodes.append({"id": table_name, "name": table_name, "columns": normalized})

    links = []
    seen = set()
    for row in links_res:
        source, target = row.get("source"), row.get("target")
        key = (source, target)
        if key in seen:
            continue
        seen.add(key)
        links.append({"source": source, "target": target})

    return {"nodes": nodes, "links": links}


@dataclass(frozen=True)
class _Final:
    """终止管道生成器并携带结构化结果的哨兵。"""
    value: QueryResult


def _start_stage(context: Optional[QueryExecutionContext], name: str):
    """Start a trace stage; a missing context keeps legacy callers working."""
    return context.trace.start_stage(name) if context is not None else None


def _finish_stage(context: Optional[QueryExecutionContext], stage, *, status="success", error=None, metadata=None):
    """Finish and publish a trace stage without changing query behavior."""
    if context is None or stage is None:
        return
    context.trace.finish_stage(stage, status=status, error=error, metadata=metadata)
    safe_record_stage(context, stage)


def _context_from_request(
    user_id: str,
    graph_id: str,
    namespaced: str,
    request_data: Any,
    *,
    database_type: Optional[str] = None,
) -> QueryExecutionContext:
    """Create a safe execution context from a request-like object."""
    return create_execution_context(
        user_id,
        graph_id,
        namespaced_graph_id=namespaced,
        request_id=getattr(request_data, "request_id", None),
        conversation_id=getattr(request_data, "conversation_id", None),
        database_type=database_type,
        model=getattr(request_data, "custom_model", None) or Config.LLM_MODEL,
    )


def _governance_decision(
    sql_query: str,
    db_type: Optional[str],
    *,
    phase: str,
) -> SqlGovernanceDecision:
    """Evaluate SQL shape using current validated configuration."""
    return evaluate_sql_governance(
        sql_query,
        db_type,
        policy=governance_config_from_config(Config),
        phase=phase,
    )


def _governance_event(
    decision: SqlGovernanceDecision,
    context: Optional[QueryExecutionContext] = None,
) -> dict[str, Any]:
    """Build a stable SSE event; SQL text is intentionally omitted."""
    return {
        "type": "sql_governance",
        "final_response": False,
        "request_id": context.request_id if context is not None else None,
        **decision.to_event(),
    }


def _record_governance(context: Optional[QueryExecutionContext], decision: SqlGovernanceDecision) -> None:
    """Copy safe governance metadata to the trace and provider."""
    if context is None:
        return
    previous = context.trace.metadata.get("sql_governance", {})
    attempts = list(previous.get("attempts", [])) if isinstance(previous, dict) else []
    attempts.append({
        "phase": decision.phase,
        "status": decision.status,
        "allowed": decision.allowed,
        "signature": decision.inspection.signature,
        "core_signature": decision.inspection.core_signature,
        "violations": [item.code for item in decision.violations],
    })
    context.trace.metadata["sql_governance"] = {
        "status": decision.status,
        "allowed": decision.allowed,
        "stable_error_code": decision.stable_error_code,
        "phase": decision.phase,
        "violations": [item.code for item in decision.violations],
        "signature": decision.inspection.signature,
        "core_signature": decision.inspection.core_signature,
        "attempts": attempts,
    }
    safe_record_event(context, "sql_governance", context.trace.metadata["sql_governance"])


def _safe_sql_signature(sql: Any) -> str:
    """Return an opaque SQL digest for fallback telemetry."""

    normalized = " ".join(str(sql or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16] if normalized else ""


def _analysis_fallback_failure_summary(
    answer: Optional[dict[str, Any]],
    failure: Optional[BaseException],
    reason: str,
) -> str:
    """Build a bounded, SQL-free explanation for the fallback model."""

    payload = {
        "reason": reason,
        "failure_type": type(failure).__name__ if failure is not None else "analysis_not_translatable",
        "failure_code": getattr(failure, "code", None),
        "is_sql_translatable": bool(answer.get("is_sql_translatable")) if answer else False,
        "missing_information": str(answer.get("missing_information", ""))[:512]
        if answer else "",
        "ambiguities": str(answer.get("ambiguities", ""))[:512] if answer else "",
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))[:2000]


def _record_analysis_fallback(
    context: Optional[QueryExecutionContext],
    payload: dict[str, Any],
) -> None:
    """Store and publish only safe best-effort provenance."""

    if context is None:
        return
    records = context.trace.metadata.setdefault("analysis_fallbacks", [])
    if isinstance(records, list):
        records.append(dict(payload))
        context.trace.record_metric("analysis_fallback_count", float(len(records)))
    safe_record_event(context, "analysis_fallback", payload)


def _record_schema_fallback(
    context: Optional[QueryExecutionContext],
    result: SchemaFallbackResult,
    *,
    reason: str,
) -> dict[str, Any]:
    """Store and return bounded retrieval-fallback provenance."""

    payload = {
        "reason": reason if reason in {"provider_error", "empty_result", "timeout"}
        else "provider_error",
        "method": str(result.method or "database_metadata")[:64],
        "status": "success",
        "table_count": result.table_count,
        "column_count": result.column_count,
        "truncated": bool(result.truncated),
    }
    if context is not None:
        records = context.trace.metadata.setdefault("schema_fallbacks", [])
        if isinstance(records, list):
            records.append(dict(payload))
            context.trace.record_metric("schema_fallback_count", float(len(records)))
        safe_record_event(context, "schema_fallback", payload)
    return payload


def _finish_context(context: Optional[QueryExecutionContext], *, status: str = "success") -> None:
    """Close a context trace; provider failures remain isolated."""
    if context is None:
        return
    try:
        context.trace.finish(status=status)
    except Exception as exc:  # pragma: no cover - defensive boundary
        context.trace.add_warning(f"trace_finish_failed:{type(exc).__name__}")


async def _run_scoped_pipeline(
    context: QueryExecutionContext,
    token,
    inner: AsyncGenerator[Union[dict, _Final], None],
) -> AsyncGenerator[Union[dict, _Final], None]:
    """Own the request ContextVar token and close the root trace exactly once.

    This wrapper deliberately handles ``CancelledError`` and generator close
    through ``finally``.  It is shared by the public query and confirmation
    generators, so validation failures that happen before the first business
    event also receive a closed trace.
    """
    completed = False
    status = "cancelled"
    try:
        async for event in inner:
            if isinstance(event, _Final):
                completed = True
                status = "error" if event.value.error_message else "success"
            yield event
        if not completed:
            status = "error"
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    except Exception:
        status = "error"
        raise
    finally:
        try:
            await inner.aclose()
        except (Exception, asyncio.CancelledError):  # pragma: no cover - cleanup boundary
            context.trace.add_warning("pipeline_inner_close_failed")
        _finish_context(context, status=status)
        try:
            current_execution_context.reset(token)
        except (ValueError, RuntimeError):
            # ``aclose`` is normally called in the creating task. If a caller
            # closes from another context, clear that context as a best effort
            # instead of leaking the request into subsequent work.
            current_execution_context.set(None)


async def collect_result(
    gen: AsyncGenerator[Union[dict, _Final], None],
) -> QueryResult:
    """排空一个管道生成器，返回最终的 ``QueryResult``。"""
    try:
        async for event in gen:
            if isinstance(event, _Final):
                result = event.value
                # The async-for returns immediately at the sentinel. Explicit
                # close makes the request wrapper's finally run now instead
                # of relying on async-generator garbage collection.
                await gen.aclose()
                return result
        raise InternalError("Pipeline produced no final result")
    finally:
        # Safe for an already exhausted/closed generator; also covers errors
        # raised before a final sentinel is emitted.
        await gen.aclose()


async def _emit_schema_refresh(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    loader_class,
    namespaced: str,
    db_url: str,
    operation_type: str,
    *,
    db: Optional["Stores"] = None,
    mark_final_response: bool = False,
) -> AsyncGenerator[dict, None]:
    """刷新图 schema 并产生标准线上事件。"""
    base = {"final_response": False} if mark_final_response else {}
    yield {
        **base,
        "type": "reasoning_step",
        "message": "Step 3: Schema change detected - refreshing graph...",
    }

    refresh_success, refresh_message = await loader_class.refresh_graph_schema(
        namespaced, db_url, db=db,
    )
    if refresh_success:
        yield {
            **base,
            "type": "schema_refresh",
            "message": (
                f"✅ Schema change detected ({operation_type} operation)\n\n"
                "🔄 Graph schema has been automatically refreshed with the "
                "latest database structure."
            ),
            "refresh_status": "success",
        }
    else:
        yield {
            **base,
            "type": "schema_refresh",
            "message": (
                f"⚠️ Schema was modified but graph refresh failed: "
                f"{refresh_message}"
            ),
            "refresh_status": "failed",
        }


def _build_query_result(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    sql_query: str,
    results: list,
    ai_response: str,
    *,
    confidence: float = 0.0,
    is_valid: bool = True,
    is_destructive: bool = False,
    requires_confirmation: bool = False,
    execution_time: float = 0.0,
    missing_information: str = "",
    ambiguities: str = "",
    explanation: str = "",
    error_message: Optional[str] = None,
    replanning_rounds: int = 0,
    supplementary_tables: Optional[list] = None,
    result_truncated: bool = False,
    result_row_limit: Optional[int] = None,
    execution_context: Optional[QueryExecutionContext] = None,
    governance: Optional[SqlGovernanceDecision] = None,
) -> QueryResult:
    """根据管道的松散状态组装一个 ``QueryResult``。"""
    context = execution_context or current_execution_context.get()
    trace = context.trace if context is not None else None
    governance_metadata = {}
    if governance is not None:
        governance_metadata = {
            "status": governance.status,
            "allowed": governance.allowed,
            "stable_error_code": governance.stable_error_code,
            "phase": governance.phase,
            "violations": [item.code for item in governance.violations],
            "signature": governance.inspection.signature,
            "core_signature": governance.inspection.core_signature,
        }
        if context is not None:
            recorded = context.trace.metadata.get("sql_governance", {})
            if isinstance(recorded, dict) and recorded.get("attempts"):
                governance_metadata["attempts"] = recorded["attempts"]
    return QueryResult(
        sql_query=sql_query,
        results=results,
        ai_response=ai_response,
        metadata=QueryMetadata(
            confidence=confidence,
            is_valid=is_valid,
            is_destructive=is_destructive,
            requires_confirmation=requires_confirmation,
            execution_time=execution_time,
            replanning_rounds=replanning_rounds,
            supplementary_tables=supplementary_tables or [],
            result_truncated=result_truncated,
            result_row_limit=result_row_limit,
            request_id=context.request_id if context is not None else None,
            stage_timings=trace.stage_timings if trace is not None else {},
            warnings=list(trace.warnings) if trace is not None else [],
            sql_governance=governance_metadata,
        ),
        analysis=QueryAnalysis(
            missing_information=missing_information,
            ambiguities=ambiguities,
            explanation=explanation,
        ),
        error_message=error_message,
    )


async def run_query(
    user_id: str,
    graph_id: str,
    chat_data: Any,
    db: Optional["Stores"] = None,
) -> AsyncGenerator[Union[dict, _Final], None]:
    """运行 Text2SQL 管道并管理请求作用域生命周期。"""
    execution_context = _context_from_request(user_id, graph_id, graph_id, chat_data)
    token = current_execution_context.set(execution_context)
    execution_context.trace = safe_start_trace(execution_context)
    scoped = _run_scoped_pipeline(
        execution_context,
        token,
        _run_query(user_id, graph_id, chat_data, db=db, execution_context=execution_context),
    )
    try:
        async for event in scoped:
            yield event
    finally:
        await scoped.aclose()


async def _run_query(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    user_id: str,
    graph_id: str,
    chat_data: Any,
    db: Optional["Stores"] = None,
    *,
    execution_context: QueryExecutionContext,
) -> AsyncGenerator[Union[dict, _Final], None]:
    """运行完整的 text2sql 管道（包括重新规划循环）。"""
    if Config.PIPELINE_V2_ENABLED:
        # Import only on the opt-in path.  The default branch below remains
        # the legacy generator with no V2 stage/capability construction or
        # additional event side effects.
        # pylint: disable=import-outside-toplevel
        from api.pipeline_v2.facade import run_pipeline_v2

        async for event in run_pipeline_v2(
            user_id,
            graph_id,
            chat_data,
            db=db,
            execution_context=execution_context,
        ):
            yield event
        return

    overall_start = time.perf_counter()
    namespaced = await resolve_graph_name(user_id, graph_id, db=db)
    execution_context.namespaced_graph_id = namespaced
    queries_history, result_history, instructions, use_user_rules = (
        validate_and_truncate_chat(chat_data)
    )
    custom_api_key = getattr(chat_data, "custom_api_key", None)
    custom_model = getattr(chat_data, "custom_model", None)
    use_memory = getattr(chat_data, "use_memory", False)
    validate_custom_model(custom_model)

    logging.info("User Query: %s", sanitize_query(queries_history[-1]))

    # Memory/Graphiti 初始化可能需要创建索引。不要让它与第一个模型请求并行，
    # 否则第三方驱动中的同步初始化会阻塞事件循环，使相关性硬超时无法准时触发。
    memory_tool_task = None

    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": "Step 1: Analyzing user query and generating SQL...",
    }

    context_stage = _start_stage(execution_context, "database_context")
    stage_start = time.perf_counter()
    db_description, db_url = await get_db_description(namespaced, db=db)
    user_rules_spec = (
        await get_user_rules(namespaced, db=db) if use_user_rules else None
    )
    db_type, loader_class = get_database_type_and_loader(db_url)
    execution_context.database_type = db_type
    _finish_stage(
        execution_context,
        context_stage,
        metadata={"database_type": db_type, "loader_available": bool(loader_class)},
    )
    logging.info(
        "pipeline stage=database_context elapsed=%.2fs",
        time.perf_counter() - stage_start,
    )
    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": "Step 1a: Database context loaded",
    }

    if not loader_class:
        yield {"type": "error", "final_response": True,
               "message": "Unable to determine database type"}
        yield _Final(_build_query_result(
            sql_query="", results=[],
            ai_response="Unable to determine database type",
            is_valid=False,
            execution_time=time.perf_counter() - overall_start,
            error_message="Unable to determine database type",
            execution_context=execution_context,
        ))
        return

    # 同一 OpenAI-compatible 端点可能严格限制并发。先完成轻量相关性判断，
    # 再发起 schema 描述改写，避免两个生成请求互相排队而停留在 Step 1a。
    agent_rel = RelevancyAgent(
        queries_history, result_history, custom_api_key, custom_model,
    )
    relevancy_trace_stage = _start_stage(execution_context, "relevancy")
    stage_start = time.perf_counter()
    relevancy_stage_timeout = (
        model_retry_budget_seconds(Config.RELEVANCY_TIMEOUT_SECONDS) + 1.0
    )
    logging.info(
        "pipeline stage=relevancy starting timeout=%.1fs",
        relevancy_stage_timeout,
    )
    relevancy_error = None
    try:
        answer_rel = await asyncio.wait_for(
            agent_rel.get_answer(queries_history[-1], db_description),
            timeout=relevancy_stage_timeout,
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        if isinstance(exc, ModelServiceError):
            model_error = exc
        elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            model_error = ModelTimeoutError()
        else:
            model_error = ModelServiceError()
        relevancy_error = model_error
        logging.warning(
            "pipeline stage=relevancy degraded code=%s status=%s elapsed=%.2fs",
            model_error.code,
            model_error.status_code,
            time.perf_counter() - stage_start,
        )
        answer_rel = {
            "status": "On-topic",
            "reason": f"degraded/fail-open: {model_error.code}",
            "suggestions": [],
        }
    relevancy_degraded = str(answer_rel.get("reason", "")).startswith(
        "degraded/fail-open"
    )
    logging.info(
        "pipeline stage=relevancy elapsed=%.2fs",
        time.perf_counter() - stage_start,
    )
    _finish_stage(
        execution_context,
        relevancy_trace_stage,
        status="degraded" if relevancy_degraded else "success",
        error=relevancy_error,
        metadata={"fail_open": relevancy_degraded},
    )
    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": (
            "Step 1b: Relevancy unavailable; continuing with SQL analysis"
            if relevancy_degraded else "Step 1b: Query intent validated"
        ),
    }

    if answer_rel["status"] != "On-topic":
        msg = "Off topic question: " + answer_rel["reason"]
        yield {"type": "followup_questions", "final_response": True, "message": msg}
        yield _Final(_build_query_result(
            sql_query="", results=[], ai_response=msg,
            is_valid=False,
            execution_time=time.perf_counter() - overall_start,
            execution_context=execution_context,
        ))
        return

    # 相关性通过后才调度 schema/指标检索。指标召回仍与 schema 检索并发，
    # 但它只使用 embedding，不会与生成模型争用同一生成队列。
    schema_trace_stage = _start_stage(execution_context, "schema_retrieval")
    find_task = asyncio.create_task(
        find(namespaced, queries_history, db_description, db=db)
    )
    metric_task = (
        asyncio.create_task(find_metrics(namespaced, queries_history[-1], db=db))
        if Config.METRICS_ENABLED else None
    )
    stage_start = time.perf_counter()
    schema_error = None
    schema_fallback_event = None
    try:
        tables = await asyncio.wait_for(
            find_task,
            timeout=Config.LLM_REQUEST_TIMEOUT_SECONDS + Config.EMBEDDING_REQUEST_TIMEOUT_SECONDS,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # retrieval provider failures stay private
        schema_error = exc
        tables = []

    # Retrieval failures are normally terminal in the legacy pipeline.  The
    # opt-in best-effort mode may instead ask the already-resolved loader for
    # real metadata, keeping the same bounded rows used by V2.  No question
    # text is used to invent a table or column here.
    needs_schema_fallback = not has_real_schema(tables)
    if getattr(Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False) and needs_schema_fallback:
        fallback_reason = "provider_error" if schema_error is not None else "empty_result"
        fallback = await fetch_schema_from_loader(
            loader_class,
            db_url,
            dialect=db_type,
            timeout_seconds=getattr(
                Config, "SCHEMA_RETRIEVAL_TIMEOUT_SECONDS",
                Config.EMBEDDING_REQUEST_TIMEOUT_SECONDS,
            ),
        )
        if fallback is not None:
            tables = list(fallback.tables)
            schema_fallback_event = _record_schema_fallback(
                execution_context, fallback, reason=fallback_reason,
            )
        elif schema_error is not None or not has_real_schema(tables):
            # Do not pass an exception/empty metadata through to Analysis and
            # let it manufacture a SQL statement.  This branch is opt-in;
            # the default legacy behavior below remains unchanged.
            failure = schema_error or RuntimeError("no usable schema")
            _finish_stage(
                execution_context,
                schema_trace_stage,
                status="error",
                error=failure,
                metadata={"tables": 0, "metrics_enabled": bool(metric_task),
                          "fallback": "failed"},
            )
            raise failure
    metric_context = (
        format_metric_context(await asyncio.wait_for(
            metric_task,
            timeout=Config.EMBEDDING_REQUEST_TIMEOUT_SECONDS,
        )) if metric_task is not None else None
    )
    logging.info(
        "pipeline stage=schema_retrieval tables=%d elapsed=%.2fs",
        len(tables), time.perf_counter() - stage_start,
    )
    _finish_stage(
        execution_context,
        schema_trace_stage,
        metadata={
            "tables": len(tables),
            "metrics_enabled": bool(metric_task),
            "fallback": bool(schema_fallback_event),
        },
    )
    if schema_fallback_event is not None:
        yield {
            "type": "schema_fallback",
            "stage": "schema_retrieval",
            "final_response": False,
            **schema_fallback_event,
        }
    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": f"Step 1c: Retrieved {len(tables)} relevant schema table(s)",
    }

    if use_memory:
        memory_tool_task = asyncio.create_task(
            _create_memory_tool(user_id, namespaced, db=db)
        )

    memory_trace_stage = _start_stage(execution_context, "memory") if use_memory else None
    memory_tool = None
    memory_context = None
    if memory_tool_task is not None:
        try:
            memory_tool = await asyncio.wait_for(
                memory_tool_task, timeout=Config.MEMORY_SEARCH_TIMEOUT_SECONDS,
            )
            memory_context = await asyncio.wait_for(
                memory_tool.search_memories(query=queries_history[-1]),
                timeout=Config.MEMORY_SEARCH_TIMEOUT_SECONDS,
            )
        except (TimeoutError, asyncio.TimeoutError):
            logging.warning(
                "pipeline stage=memory timed out after %.1fs; continuing without memory",
                Config.MEMORY_SEARCH_TIMEOUT_SECONDS,
            )
            memory_tool = None
            memory_context = None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logging.warning(
                "pipeline stage=memory unavailable (%s); continuing without memory",
                type(exc).__name__,
            )
            memory_tool = None
            memory_context = None

    _finish_stage(
        execution_context,
        memory_trace_stage,
        status="success" if memory_tool is not None else "degraded",
    )

    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": "Step 1d: Generating SQL from the selected schema",
    }

    analysis_trace_stage = _start_stage(execution_context, "analysis")
    stage_start = time.perf_counter()
    agent_an = AnalysisAgent(
        queries_history, result_history, custom_api_key, custom_model,
    )

    # Best-effort SQL is deliberately opt-in.  The helper shares the same
    # bounded generator, parser and deterministic probe with Pipeline V2 so
    # Legacy does not grow a second SQL-generation implementation.
    best_effort_generator = (
        BestEffortSqlGenerator(
            custom_api_key=custom_api_key,
            custom_model=custom_model,
        )
        if getattr(Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False)
        else None
    )
    best_effort_used = False

    async def _try_best_effort(
        answer: Optional[dict[str, Any]],
        *,
        reason: str,
        failure: Optional[BaseException] = None,
    ) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
        """Recover a read-only candidate after Analysis/replan failure."""

        nonlocal best_effort_used
        if (
            best_effort_generator is None
            or not read_only_question_allowed(queries_history[-1])
            or not has_real_schema(tables)
        ):
            return None
        request = BestEffortSqlRequest(
            question=str(queries_history[-1])[:2_048],
            instructions=str(instructions or "")[:2_000],
            schema_text=schema_text_from_rows(tables),
            dialect=str(db_type or "mysql")[:32],
            failure_summary=_analysis_fallback_failure_summary(answer, failure, reason),
            known_tables=known_table_names(tables),
            known_columns=known_column_names(tables),
        )
        method = "model"
        attempts = 0
        sql = ""
        supplied_deterministic_probe = False
        try:
            # The generator itself owns exactly two one-shot provider calls;
            # this outer guard prevents a hung optional recovery from holding
            # the Legacy pipeline indefinitely.
            fallback_timeout = max(
                1.0,
                2.0 * float(getattr(Config, "LLM_REQUEST_TIMEOUT_SECONDS", 60.0))
                + 2.0,
            )
            value = await asyncio.wait_for(
                best_effort_generator.generate(request),
                timeout=fallback_timeout,
            )
            if isinstance(value, BestEffortSqlResult):
                sql = str(value.sql_query or "").strip()
                method = value.method
                attempts = value.attempts
                supplied_deterministic_probe = bool(value.deterministic_probe)
            elif isinstance(value, dict):
                sql = str(value.get("sql_query") or value.get("sql") or "").strip()
                method = str(value.get("method") or "model")
                attempts = int(value.get("attempts") or 0)
                supplied_deterministic_probe = bool(value.get("deterministic_probe"))
            else:
                sql = str(getattr(value, "sql_query", value) or "").strip()
                method = str(getattr(value, "method", "model") or "model")
                attempts = int(getattr(value, "attempts", 0) or 0)
                supplied_deterministic_probe = bool(
                    getattr(value, "deterministic_probe", False)
                )
            supplied_deterministic_probe = (
                supplied_deterministic_probe or method == "deterministic_probe"
            )
            if supplied_deterministic_probe:
                sql = ""
            if sql:
                sql = validate_read_only_sql(
                    sql,
                    db_type,
                    known_table_names(tables),
                    known_column_names(tables),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # fallback is advisory and fails closed
            diagnostics = getattr(best_effort_generator, "last_diagnostics", None)
            if isinstance(exc, BestEffortSqlError):
                attempts = exc.attempts
            elif isinstance(diagnostics, dict):
                try:
                    attempts = int(diagnostics.get("attempts") or 0)
                except (TypeError, ValueError):
                    attempts = 0
            sql = ""

        # Keep deterministic schema probing as an in-memory diagnostic only.
        # It must never become the Legacy answer or be executed downstream.
        diagnostic_probe_available = bool(
            not sql and deterministic_schema_probe(tables, db_type)
        )
        deterministic = False
        if method not in {"model", "recovered"}:
            method = "model"
        try:
            attempts = max(0, int(attempts or 0))
        except (TypeError, ValueError):
            attempts = 0
        payload = {
            "reason": reason if reason in {"analysis_error", "replan_exhausted"}
            else "analysis_error",
            "method": method,
            "attempts": attempts,
            "best_effort_attempts": attempts,
            "sql_signature": _safe_sql_signature(sql),
            "deterministic_probe": deterministic,
            "diagnostic_probe_available": diagnostic_probe_available,
            "best_effort_status": "success" if sql else "failed",
            "best_effort_failure_code": (
                getattr(failure, "code", None) if not sql and failure is not None
                else getattr(best_effort_generator, "last_diagnostics", {}).get("reason")
                if not sql and isinstance(getattr(best_effort_generator, "last_diagnostics", None), dict)
                else None
            ),
            "status": "success" if sql else "failed",
        }
        _record_analysis_fallback(execution_context, payload)
        if not sql:
            return None
        best_effort_used = True
        result = BestEffortSqlResult(
            sql_query=sql,
            method=method,
            attempts=attempts,
            deterministic_probe=deterministic,
        )
        return fallback_analysis_result(result, tables, reason=payload["reason"]), payload

    try:
        answer_an = await agent_an.get_analysis(
            queries_history[-1], tables, db_description, instructions, memory_context,
            db_type, user_rules_spec, metric_context,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        recovered = await _try_best_effort(None, reason="analysis_error", failure=exc)
        if recovered is None:
            _finish_stage(execution_context, analysis_trace_stage, status="error", error=exc)
            raise
        answer_an, fallback_event = recovered
        yield {"type": "analysis_fallback", "stage": "analysis", "final_response": False,
               **fallback_event}
    logging.info(
        "pipeline stage=analysis elapsed=%.2fs",
        time.perf_counter() - stage_start,
    )
    _finish_stage(execution_context, analysis_trace_stage)

    # ------------------------------------------------------------------
    # 动态重新规划循环（见 docs/05-replanning-loop.md）
    # ------------------------------------------------------------------
    used_descriptions: set[str] = set()
    max_rounds = Config.SCHEMA_REEXPLORATION_ROUNDS
    replanning_rounds = 0
    supplementary_tables: list[str] = []
    reexploration_trace_stage = _start_stage(execution_context, "schema_reexploration")

    for round_no in range(1, max_rounds + 1):
        if answer_an["is_sql_translatable"]:
            break  # 出口 ①

        descriptions = normalize_descriptions(answer_an, used=used_descriptions)
        if not descriptions:  # 出口 ②：失败与 schema 无关
            break

        try:
            new_tables = await find(
                namespaced, queries_history, db_description, db=db,
                descriptions=descriptions,  # 路径 B：无需 LLM
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logging.warning("Re-exploration find() failed: %s", exc)
            break

        merged = merge_table_results(tables, new_tables)
        existing = {str(t[0]).casefold() for t in tables if t}
        new_names = [
            t[0] for t in new_tables
            if t and t[0] and str(t[0]).casefold() not in existing
        ]
        # Legacy remains compatible with the historical table-only event, but
        # must not discard useful same-table column progress now that V2 can
        # return concrete column evidence on a re-search.
        old_columns = {
            f"{str(row[0]).casefold()}.{str(column.get('columnName')).casefold()}"
            for row in tables
            if isinstance(row, (list, tuple)) and len(row) > 3
            for column in (row[3] or ())
            if isinstance(column, dict) and column.get("columnName")
        }
        new_column_refs = [
            f"{str(row[0])}.{str(column.get('columnName'))}"
            for row in new_tables
            if isinstance(row, (list, tuple)) and len(row) > 3
            for column in (row[3] or ())
            if isinstance(column, dict) and column.get("columnName")
            and f"{str(row[0]).casefold()}.{str(column.get('columnName')).casefold()}" not in old_columns
        ]

        logging.info(
            "replanning round=%s descs=%s new=%s",
            round_no, descriptions, new_names,
        )
        yield {
            "type": "schema_reexploration",
            "final_response": False,
            "round": round_no,
            "num_new_tables": len(new_names),
            "new_column_refs": new_column_refs[:128],
            "new_column_count": len(new_column_refs),
            "schema_progress_type": (
                "new_tables_and_columns" if new_names and new_column_refs
                else "new_tables_only" if new_names
                else "new_columns_only" if new_column_refs else None
            ),
            "new_tables": new_names,
            "message": (
                f"Step 1b: Re-exploring schema (round {round_no}/{max_rounds}) "
                f"- found {len(new_names)} additional table(s)"
            ),
        }

        if not new_names and not new_column_refs:  # 出口 ③：没有进展
            break

        replanning_rounds = round_no
        supplementary_tables.extend(new_names)
        tables, truncated = apply_schema_budget(
            merged, mark_new=new_names, round_no=round_no,
        )
        if truncated:
            logging.info("Schema budget truncated at round %s", round_no)

        agent_an.remember_failed_analysis(answer_an)  # L3：紧凑摘要写回
        try:
            answer_an = await agent_an.get_analysis(
                queries_history[-1], tables, db_description, instructions,
                memory_context, db_type, user_rules_spec, metric_context,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            recovered = await _try_best_effort(answer_an, reason="analysis_error", failure=exc)
            if recovered is None:
                _finish_stage(execution_context, analysis_trace_stage, status="error", error=exc)
                raise
            answer_an, fallback_event = recovered
            yield {"type": "analysis_fallback", "stage": "analysis", "final_response": False,
                   **fallback_event}
            break

    _finish_stage(
        execution_context,
        reexploration_trace_stage,
        metadata={
            "rounds": replanning_rounds,
            "supplementary_tables": len(supplementary_tables),
        },
    )

    if not answer_an["is_sql_translatable"] and not best_effort_used:
        recovered = await _try_best_effort(answer_an, reason="replan_exhausted")
        if recovered is not None:
            answer_an, fallback_event = recovered
            yield {"type": "analysis_fallback", "stage": "analysis", "final_response": False,
                   **fallback_event}

    # ------------------------------------------------------------------
    # 循环后：只发出一次 sql_query（最终值），然后执行
    # ------------------------------------------------------------------
    yield {
        "type": "sql_query",
        "data": answer_an["sql_query"],
        "conf": answer_an["confidence"],
        "miss": answer_an["missing_information"],
        "amb": answer_an["ambiguities"],
        "exp": answer_an["explanation"],
        "is_valid": answer_an["is_sql_translatable"],
        "final_response": False,
    }

    if not answer_an["is_sql_translatable"]:
        follow_up_agent = FollowUpAgent(
            queries_history, result_history, custom_api_key, custom_model,
        )
        follow_up = await follow_up_agent.generate_follow_up_question(
            user_question=queries_history[-1],
            analysis_result=answer_an,
        )
        yield {
            "type": "followup_questions",
            "final_response": True,
            "message": follow_up,
            "missing_information": answer_an.get("missing_information", ""),
            "ambiguities": answer_an.get("ambiguities", ""),
        }
        yield _Final(_build_query_result(
            sql_query=answer_an.get("sql_query", ""),
            results=[],
            ai_response=follow_up,
            confidence=answer_an.get("confidence", 0.0),
            is_valid=False,
            execution_time=time.perf_counter() - overall_start,
            missing_information=answer_an.get("missing_information", ""),
            ambiguities=answer_an.get("ambiguities", ""),
            explanation=answer_an.get("explanation", ""),
            replanning_rounds=replanning_rounds,
            supplementary_tables=supplementary_tables,
            execution_context=execution_context,
        ))
        return

    # 使用我们已经加载的表集为标识符自动添加引号。
    known_tables = {t[0] for t in tables} if tables else set()
    sanitized_sql, was_modified = auto_quote_sql_identifiers(
        answer_an["sql_query"], known_tables, db_type,
    )
    if was_modified:
        logging.info("SQL query auto-sanitized: quoted table names with special characters")
        answer_an["sql_query"] = sanitized_sql

    sql_query = answer_an["sql_query"]
    governance_trace_stage = _start_stage(execution_context, "sql_governance")
    governance_decision = _governance_decision(sql_query, db_type, phase="generated")
    _record_governance(execution_context, governance_decision)
    for violation in governance_decision.violations:
        execution_context.trace.add_warning(f"sql_governance:{violation.code}")
    if governance_decision.enabled:
        yield _governance_event(governance_decision, execution_context)
    _finish_stage(
        execution_context,
        governance_trace_stage,
        status="error" if not governance_decision.allowed else "success",
        metadata={"status": governance_decision.status},
    )
    if not governance_decision.allowed:
        message = "SQL governance policy rejected the query"
        yield {
            "type": "error",
            "final_response": True,
            "error_code": governance_decision.stable_error_code or "sql_governance_violation",
            "message": message,
        }
        yield _Final(_build_query_result(
            sql_query=sql_query,
            results=[],
            ai_response=message,
            confidence=answer_an.get("confidence", 0.0),
            is_valid=False,
            execution_time=time.perf_counter() - overall_start,
            error_message=message,
            missing_information=answer_an.get("missing_information", ""),
            ambiguities=answer_an.get("ambiguities", ""),
            explanation=answer_an.get("explanation", ""),
            replanning_rounds=replanning_rounds,
            supplementary_tables=supplementary_tables,
            execution_context=execution_context,
            governance=governance_decision,
        ))
        return
    sql_type, is_destructive = detect_destructive_operation(sql_query, db_type)
    on_demo = is_general_graph(namespaced)

    if is_destructive and on_demo:
        yield {
            "type": "error",
            "final_response": True,
            "message": "Destructive operation not allowed on demo graphs",
        }
        yield _Final(_build_query_result(
            sql_query=sql_query, results=[],
            ai_response="Destructive operation not allowed on demo graphs",
            confidence=answer_an.get("confidence", 0.0),
            is_valid=True, is_destructive=True,
            execution_time=time.perf_counter() - overall_start,
            error_message="Destructive operation not allowed on demo graphs",
            replanning_rounds=replanning_rounds,
            supplementary_tables=supplementary_tables,
            execution_context=execution_context,
            governance=governance_decision,
        ))
        return

    if is_destructive:
        confirmation_msg = build_destructive_confirmation_message(sql_type, sql_query)
        yield {
            "type": "destructive_confirmation",
            "message": confirmation_msg,
            "sql_query": sql_query,
            "operation_type": sql_type,
            "final_response": False,
        }
        yield _Final(_build_query_result(
            sql_query=sql_query, results=[], ai_response=confirmation_msg,
            confidence=answer_an.get("confidence", 0.0),
            is_valid=True, is_destructive=True, requires_confirmation=True,
            execution_time=time.perf_counter() - overall_start,
            replanning_rounds=replanning_rounds,
            supplementary_tables=supplementary_tables,
            execution_context=execution_context,
            governance=governance_decision,
        ))
        return

    yield {
        "type": "reasoning_step",
        "final_response": False,
        "message": "Step 2: Executing SQL query",
    }

    is_schema_modifying, operation_type = check_schema_modification(sql_query, loader_class)

    execution_error_msg = None
    query_results: list = []
    user_readable_response = ""
    execution_trace_stage = _start_stage(execution_context, "execution")

    try:
        try:
            query_results = await asyncio.wait_for(
                asyncio.to_thread(loader_class.execute_sql_query, sql_query, db_url),
                timeout=Config.QUERY_TIMEOUT_SECONDS,
            )
        except Exception as exec_error:  # pylint: disable=broad-exception-caught
            yield {
                "type": "reasoning_step",
                "final_response": False,
                "message": "Step 2a: SQL execution failed, attempting to heal query...",
            }
            healing_trace_stage = _start_stage(execution_context, "healing")
            last_healing_governance: dict[str, SqlGovernanceDecision] = {}
            healer = HealerAgent(max_healing_attempts=3)

            def _run_sql(sql: str):
                healed_governance = _governance_decision(sql, db_type, phase="healed")
                last_healing_governance["decision"] = healed_governance
                _record_governance(execution_context, healed_governance)
                if not healed_governance.allowed:
                    raise InvalidArgumentError(
                        "SQL governance policy rejected healed SQL"
                    )
                healed_type, healed_destructive = detect_destructive_operation(sql, db_type)
                if healed_destructive:
                    raise InvalidArgumentError(
                        "Healed SQL rejected: it performs a destructive "
                        f"{healed_type} operation, which requires explicit "
                        "user confirmation and cannot run during auto-healing."
                    )
                return loader_class.execute_sql_query(sql, db_url)

            healing_result = await healer.heal_and_execute(
                initial_sql=sql_query,
                initial_error=str(exec_error),
                execute_sql_func=_run_sql,
                db_description=db_description,
                question=queries_history[-1],
                database_type=db_type,
            )

            if not healing_result.get("success"):
                _finish_stage(
                    execution_context,
                    healing_trace_stage,
                    status="error",
                    metadata={"attempts": healing_result.get("attempts", 0)},
                )
                yield {
                    "type": "healing_failed",
                    "final_response": False,
                    "message": (
                        f"❌ Failed to heal query after "
                        f"{healing_result.get('attempts', 0)} attempt(s)"
                    ),
                    "final_error": healing_result.get("final_error", str(exec_error)),
                }
                raise exec_error

            sql_query = healing_result["sql_query"]
            answer_an["sql_query"] = sql_query
            query_results = healing_result["query_results"]
            healed_governance = _governance_decision(sql_query, db_type, phase="healed_final")
            _record_governance(execution_context, healed_governance)
            if healed_governance.enabled:
                yield _governance_event(healed_governance, execution_context)
            if not healed_governance.allowed:
                _finish_stage(
                    execution_context,
                    healing_trace_stage,
                    status="error",
                    metadata={"attempts": healing_result.get("attempts", 0)},
                )
                raise InvalidArgumentError("SQL governance policy rejected healed SQL")
            _finish_stage(
                execution_context,
                healing_trace_stage,
                metadata={"attempts": healing_result.get("attempts", 0)},
            )
            governance_decision = healed_governance

            yield {
                "type": "healing_success",
                "final_response": False,
                "message": (
                    f"✅ Query healed and executed successfully after "
                    f"{healing_result.get('attempts', 0)} attempt(s)"
                ),
                "healed_sql": sql_query,
                "attempts": healing_result.get("attempts", 0),
            }

        if query_results:
            yield {
                "type": "query_result",
                "data": query_results,
                "final_response": False,
            }

        if getattr(query_results, "truncated", False):
            yield {
                "type": "result_truncated",
                "final_response": False,
                "message": (
                    "Query returned more rows than the configured limit; "
                    f"showing the first {query_results.row_limit} rows."
                ),
                "row_limit": query_results.row_limit,
            }

        if is_schema_modifying:
            async for ev in _emit_schema_refresh(
                loader_class, namespaced, db_url, operation_type,
                db=db, mark_final_response=True,
            ):
                yield ev

        step_num = "4" if is_schema_modifying else "3"
        yield {
            "type": "reasoning_step",
            "final_response": False,
            "message": f"Step {step_num}: Generating user-friendly response",
        }

        user_readable_response = await format_ai_response(
            queries_history=queries_history,
            result_history=result_history,
            sql_query=sql_query,
            query_results=query_results,
            db_description=db_description,
            custom_api_key=custom_api_key,
            custom_model=custom_model,
        )

        yield {
            "type": "ai_response",
            "final_response": True,
            "message": user_readable_response,
        }
        _finish_stage(execution_context, execution_trace_stage)
    except Exception as e:  # pylint: disable=broad-exception-caught
        _finish_stage(execution_context, execution_trace_stage, status="error", error=e)
        execution_error_msg = str(e)
        logging.error("Error executing SQL query: %s", str(e))  # nosemgrep
        yield {
            "type": "error",
            "final_response": True,
            "message": "Error executing SQL query",
        }
        if not user_readable_response:
            user_readable_response = f"Error executing SQL query: {execution_error_msg}"

    if memory_tool is not None:
        full_response = {
            "question": queries_history[-1],
            "generated_sql": answer_an.get("sql_query", ""),
            "answer": user_readable_response,
            "success": execution_error_msg is None,
        }
        if execution_error_msg:
            full_response["error"] = execution_error_msg
        save_memory_background(
            memory_tool=memory_tool,
            question=queries_history[-1],
            sql_query=answer_an.get("sql_query", ""),
            success=execution_error_msg is None,
            error=execution_error_msg or "",
            full_response=full_response,
            chat_histories=[queries_history, result_history],
        )

    yield _Final(_build_query_result(
        sql_query=answer_an.get("sql_query", ""),
        results=query_results if execution_error_msg is None else [],
        ai_response=user_readable_response,
        confidence=answer_an.get("confidence", 0.0),
        is_valid=True,
        is_destructive=is_destructive,
        execution_time=time.perf_counter() - overall_start,
        missing_information=answer_an.get("missing_information", ""),
        ambiguities=answer_an.get("ambiguities", ""),
        explanation=answer_an.get("explanation", ""),
        error_message=execution_error_msg,
        replanning_rounds=replanning_rounds,
        supplementary_tables=supplementary_tables,
        result_truncated=bool(getattr(query_results, "truncated", False)),
        result_row_limit=getattr(query_results, "row_limit", None),
        execution_context=execution_context,
        governance=governance_decision,
    ))


async def run_confirmed(
    user_id: str,
    graph_id: str,
    confirm_data: Any,
    db: Optional["Stores"] = None,
) -> AsyncGenerator[Union[dict, _Final], None]:
    """执行已确认 SQL，并管理请求作用域生命周期。"""
    execution_context = _context_from_request(user_id, graph_id, graph_id, confirm_data)
    token = current_execution_context.set(execution_context)
    execution_context.trace = safe_start_trace(execution_context)
    scoped = _run_scoped_pipeline(
        execution_context,
        token,
        _run_confirmed(user_id, graph_id, confirm_data, db=db, execution_context=execution_context),
    )
    try:
        async for event in scoped:
            yield event
    finally:
        await scoped.aclose()


async def _run_confirmed(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    user_id: str,
    graph_id: str,
    confirm_data: Any,
    db: Optional["Stores"] = None,
    *,
    execution_context: QueryExecutionContext,
) -> AsyncGenerator[Union[dict, _Final], None]:
    """执行用户已确认的破坏性 SQL 操作（不做自动修复）。"""
    overall_start = time.perf_counter()
    namespaced = await resolve_graph_name(user_id, graph_id, db=db)
    execution_context.namespaced_graph_id = namespaced

    if is_general_graph(namespaced):
        raise InvalidArgumentError("Destructive operations are not allowed on demo graphs")

    confirmation = (getattr(confirm_data, "confirmation", "") or "").strip().upper()
    sql_query = getattr(confirm_data, "sql_query", "") or ""
    queries_history = getattr(confirm_data, "chat", []) or []
    custom_api_key = getattr(confirm_data, "custom_api_key", None)
    custom_model = getattr(confirm_data, "custom_model", None)
    validate_custom_model(custom_model)

    if not sql_query:
        raise InvalidArgumentError("No SQL query provided")

    question = (
        queries_history[-1] if queries_history else "Destructive operation confirmation"
    )

    if confirmation != "CONFIRM":
        yield {
            "type": "operation_cancelled",
            "message": (
                "Operation cancelled. The destructive SQL query was not executed."
            ),
        }
        yield _Final(_build_query_result(
            sql_query=sql_query, results=[],
            ai_response="Operation cancelled. The destructive SQL query was not executed.",
            is_valid=True, is_destructive=True,
            execution_time=time.perf_counter() - overall_start,
            execution_context=execution_context,
        ))
        return

    use_memory = bool(getattr(confirm_data, "use_memory", False))
    memory_tool = None
    execution_error_msg = None
    user_readable_response = ""
    query_results: list = []
    governance_decision: Optional[SqlGovernanceDecision] = None

    try:
        if use_memory:
            memory_tool = await _create_memory_tool(user_id, namespaced, db=db)
        db_description, db_url = await get_db_description(namespaced, db=db)
        db_type, loader_class = get_database_type_and_loader(db_url)
        execution_context.database_type = db_type

        if not loader_class:
            yield {"type": "error", "message": "Unable to determine database type"}
            yield _Final(_build_query_result(
                sql_query=sql_query, results=[],
                ai_response="Unable to determine database type",
                is_valid=False, is_destructive=True,
                execution_time=time.perf_counter() - overall_start,
                error_message="Unable to determine database type",
                execution_context=execution_context,
            ))
            return

        yield {"type": "reasoning_step",
               "message": "Step 2: Executing confirmed SQL query"}

        sql_query, was_modified = await quote_identifiers_from_graph(
            sql_query=sql_query, graph_id=namespaced, db_type=db_type, db=db,
        )
        if was_modified:
            logging.info("Confirmed SQL query auto-sanitized")

        governance_trace_stage = _start_stage(execution_context, "sql_governance")
        governance_decision = _governance_decision(sql_query, db_type, phase="confirmed")
        _record_governance(execution_context, governance_decision)
        for violation in governance_decision.violations:
            execution_context.trace.add_warning(f"sql_governance:{violation.code}")
        if governance_decision.enabled:
            yield _governance_event(governance_decision, execution_context)
        _finish_stage(
            execution_context,
            governance_trace_stage,
            status="error" if not governance_decision.allowed else "success",
            metadata={"status": governance_decision.status},
        )
        if not governance_decision.allowed:
            message = "SQL governance policy rejected the confirmed query"
            yield {
                "type": "error",
                "final_response": True,
                "error_code": governance_decision.stable_error_code or "sql_governance_violation",
                "message": message,
            }
            yield _Final(_build_query_result(
                sql_query=sql_query,
                results=[],
                ai_response=message,
                is_valid=False,
                is_destructive=True,
                execution_time=time.perf_counter() - overall_start,
                error_message=message,
                execution_context=execution_context,
                governance=governance_decision,
            ))
            return

        is_schema_modifying, operation_type = check_schema_modification(
            sql_query, loader_class,
        )
        query_results = await asyncio.wait_for(
            asyncio.to_thread(loader_class.execute_sql_query, sql_query, db_url),
            timeout=Config.QUERY_TIMEOUT_SECONDS,
        )
        yield {"type": "query_result", "data": query_results}
        if getattr(query_results, "truncated", False):
            yield {
                "type": "result_truncated",
                "message": (
                    "Query returned more rows than the configured limit; "
                    f"showing the first {query_results.row_limit} rows."
                ),
                "row_limit": query_results.row_limit,
            }

        if is_schema_modifying:
            async for ev in _emit_schema_refresh(
                loader_class, namespaced, db_url, operation_type, db=db,
            ):
                yield ev

        step_num = "4" if is_schema_modifying else "3"
        yield {"type": "reasoning_step",
               "message": f"Step {step_num}: Generating user-friendly response"}

        user_readable_response = await format_ai_response(
            queries_history=queries_history or [question],
            result_history=None,
            sql_query=sql_query,
            query_results=query_results,
            db_description=db_description,
            custom_api_key=custom_api_key,
            custom_model=custom_model,
        )

        yield {"type": "ai_response", "message": user_readable_response}

    except Exception as e:  # pylint: disable=broad-exception-caught
        execution_error_msg = str(e) or "Error executing query"
        logging.error("Error executing confirmed SQL query: %s", str(e))  # nosemgrep
        yield {"type": "error", "message": execution_error_msg}
        if not user_readable_response:
            user_readable_response = execution_error_msg

    if memory_tool is not None:
        save_memory_background(
            memory_tool=memory_tool,
            question=question,
            sql_query=sql_query,
            success=execution_error_msg is None,
            error=execution_error_msg or "",
        )

    yield _Final(_build_query_result(
        sql_query=sql_query,
        results=query_results if execution_error_msg is None else [],
        ai_response=user_readable_response,
        is_valid=True, is_destructive=True,
        execution_time=time.perf_counter() - overall_start,
        error_message=execution_error_msg,
        result_truncated=bool(getattr(query_results, "truncated", False)),
        result_row_limit=getattr(query_results, "row_limit", None),
        execution_context=execution_context,
        governance=governance_decision,
    ))


async def _resolve_refresh_target(
    user_id: str, graph_id: str, db: Optional["Stores"] = None,
) -> tuple[str, str]:
    """校验刷新先决条件并返回 ``(namespaced, db_url)``。"""
    namespaced = await resolve_graph_name(user_id, graph_id, db=db)
    if is_general_graph(namespaced):
        raise InvalidArgumentError("Demo graphs cannot be refreshed")

    _, db_url = await get_db_description(namespaced, db=db)
    if not db_url or db_url == "No URL available for this database.":
        raise InternalError("No database URL found for this graph")

    return namespaced, db_url


async def refresh_database_schema(user_id: str, graph_id: str, db=None):
    """从源数据库中手动刷新图 schema。"""
    try:
        namespaced, db_url = await _resolve_refresh_target(user_id, graph_id, db=db)
        _, loader_class = get_database_type_and_loader(db_url)
        if loader_class is None:
            raise InvalidArgumentError("Unsupported database URL")

        async def generate():
            yield '{"type":"reasoning_step","message":"Refreshing database schema..."}' + MESSAGE_DELIMITER
            success, message = await loader_class.refresh_graph_schema(
                namespaced, db_url, db=db,
            )
            event = {
                "type": "final_result" if success else "error",
                "success": success,
                "message": message,
            }
            import json  # pylint: disable=import-outside-toplevel
            yield json.dumps(event) + MESSAGE_DELIMITER

        return generate()
    except (InvalidArgumentError, InternalError):
        raise
    except Exception as e:
        logging.error("Error in refresh_graph_schema: %s", str(e))
        raise InternalError("Internal server error while refreshing schema") from e


async def refresh_schema_for_sdk(
    user_id: str, graph_id: str, db: Optional["Stores"] = None,
) -> RefreshResult:
    """面向 SDK 的 schema 刷新，返回结构化 ``RefreshResult``。"""
    try:
        namespaced, db_url = await _resolve_refresh_target(user_id, graph_id, db=db)
    except (InvalidArgumentError, InternalError) as e:
        return RefreshResult(success=False, message=str(e))

    try:
        _, loader_class = get_database_type_and_loader(db_url)
        if loader_class is None:
            return RefreshResult(success=False, message="Unsupported database URL")
        success, message = await loader_class.refresh_graph_schema(
            namespaced, db_url, db=db,
        )
        return RefreshResult(success=success, message=message)
    except (ConnectionError, OSError) as e:
        logging.error("Error refreshing schema: %s", str(e))
        return RefreshResult(success=False, message=f"Failed to refresh schema: {str(e)}")


async def delete_database(user_id: str, graph_id: str, db=None):
    """从 Neo4j 和 Chroma 删除指定的图（命名空间化）。"""
    namespaced = await resolve_graph_name(user_id, graph_id, db=db)
    if is_general_graph(namespaced):
        raise InvalidArgumentError("Demo graphs cannot be deleted")

    stores = resolve_stores(db)
    try:
        await stores.neo4j.delete_graph(
            namespaced, memory_group_id=memory_group_id(user_id, namespaced)
        )
        await stores.chroma.delete(Config.CHROMA_TABLES_COLLECTION, {"graph_id": namespaced})
        await stores.chroma.delete(Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": namespaced})
        await stores.chroma.delete(Config.CHROMA_METRICS_COLLECTION, {"graph_id": namespaced})
        await stores.chroma.delete(
            Config.CHROMA_QUERY_MEMORIES_COLLECTION,
            query_memory_filter(user_id, namespaced),
        )
        return {"success": True, "graph": graph_id}
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.exception("Failed to delete graph %s: %s", sanitize_log_input(namespaced), e)
        raise InternalError("Failed to delete graph") from e
