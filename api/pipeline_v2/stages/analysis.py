"""Analysis and bounded schema re-planning stage for Pipeline V2."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any, Callable, Mapping, Optional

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
from api.config import Config
from api.observability import QueryExecutionContext
from api.observability.provider import safe_record_event
from api.graph import apply_schema_budget, merge_table_results, normalize_descriptions

from ..delivery import DeliveryEventSink
from ..models import ReplanningState, SqlCandidate, StageResult
from ..state import (
    PipelineState,
    _deep_freeze,
    _deep_thaw,
    _safe_text,
    _safe_value,
    _sql_signature,
)
from .context import (
    _emit_delivery,
    _error,
    _error_payload,
    _invoke,
    _state_value,
    _with_timeout,
)


def _as_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    for method_name in ("model_dump", "dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            dumped = method()
            if isinstance(dumped, Mapping):
                return dict(dumped)
    raise ValueError("analysis dependency returned an invalid result")


def _table_name(row: Any) -> Optional[str]:
    if isinstance(row, Mapping):
        name = row.get("name", row.get("table_name", row.get("id", row.get("table"))))
    elif isinstance(row, (list, tuple)) and row:
        name = row[0]
    else:
        name = getattr(row, "table_name", getattr(row, "name", None))
    return str(name) if name else None


def _table_rows(value: Any) -> list[Any]:
    if not isinstance(value, Mapping) and hasattr(value, "tables"):
        value = getattr(value, "tables")
    if isinstance(value, Mapping):
        for key in ("tables", "table_rows", "results", "data"):
            if key in value:
                value = value[key]
                break
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(_deep_thaw(value))
    return []


def _text_field(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "- " + "- ".join(_safe_text(item, 512) for item in value)
    return _safe_text(value, 2000) if value else ""


def _confidence(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    if result > 1.0:
        result /= 100.0
    return max(0.0, min(1.0, result))


def _safe_analysis(answer: Mapping[str, Any]) -> Mapping[str, Any]:
    """Create a bounded copy before PipelineState applies its SQL filtering."""

    return _deep_freeze({
        str(key): _safe_value(value)
        for key, value in answer.items()
        if str(key).lower() not in {"sql", "sql_query", "statement", "query_string"}
    })


def _schema_fingerprint(tables: list[Any]) -> str:
    """Hash only table/column shape to stop no-progress replanning."""

    shape = []
    for row in tables:
        name = _table_name(row)
        columns = []
        if isinstance(row, (list, tuple)) and len(row) > 3:
            for column in row[3] or []:
                if isinstance(column, Mapping):
                    name_value = column.get("columnName", column.get("name", ""))
                    if name_value:
                        columns.append(str(name_value).casefold())
        if name:
            shape.append([str(name).casefold(), sorted(set(columns))])
    payload = json.dumps(
        sorted(shape, key=lambda item: (item[0], item[1])),
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_REPLAN_TERMINATION_REASONS = frozenset({
    "no_rewrite_descriptions",
    "supplementary_retrieval_error",
    "no_new_tables",
    "neighbor_no_new_tables",
    "schema_fingerprint_unchanged",
    "no_schema_progress",
    "schema_fingerprint_repeated",
    "neighbor_no_schema_progress",
    "max_rounds_exhausted",
    "analysis_still_not_translatable",
})


def _column_refs(rows: Any, *, limit: int = 128) -> list[str]:
    """Return bounded canonical ``table.column`` identifiers from schema rows."""

    refs: list[str] = []
    seen: set[str] = set()
    for row in _table_rows(rows):
        table = _table_name(row)
        if not table or not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        for column in row[3] or ():
            if not isinstance(column, Mapping):
                continue
            name = column.get("columnName", column.get("name"))
            if not name:
                continue
            ref = f"{table}.{name}"
            if not re.fullmatch(
                r"[A-Za-z0-9_$-]{1,96}\.[A-Za-z0-9_$-]{1,96}", ref,
            ):
                continue
            key = ref.casefold()
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
            if len(refs) >= limit:
                return refs
    return refs


def _safe_column_refs(value: Any, *, limit: int = 128) -> list[str]:
    """Allow-list identifier-only table.column diagnostics."""

    values = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
    refs: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = _safe_text(item, 192).strip()
        if not text or "\n" in text or "\r" in text:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_$-]{1,96}\.[A-Za-z0-9_$-]{1,96}", text):
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        refs.append(text)
        if len(refs) >= limit:
            break
    return refs


def _new_column_refs(before: Any, incoming: Any, *, limit: int = 128) -> list[str]:
    """Find concrete columns present in a retrieval result but not before it."""

    before_keys: set[str] = {
        ref.casefold() for ref in _column_refs(before, limit=10_000)
    }
    before_table_names = {
        str(name).casefold(): str(name)
        for name in (_table_name(row) for row in _table_rows(before))
        if name
    }
    result: list[str] = []
    for ref in _column_refs(incoming, limit=10_000):
        table, column = ref.split(".", 1)
        canonical_ref = f"{before_table_names.get(table.casefold(), table)}.{column}"
        if canonical_ref.casefold() not in before_keys:
            result.append(canonical_ref)
            if len(result) >= limit:
                break
    return result


def _schema_progress_type(new_names: list[str], new_columns: list[str]) -> Optional[str]:
    """Classify a supplementary retrieval's table/column progress."""

    has_tables = bool(new_names)
    has_columns = bool(new_columns)
    if has_tables and has_columns:
        return "new_tables_and_columns"
    if has_tables:
        return "new_tables_only"
    if has_columns:
        return "new_columns_only"
    return None


def _semantic_retry_required(answer: Mapping[str, Any], state: PipelineState) -> bool:
    """Return whether one bounded evidence-aware semantic recheck is useful."""

    if answer.get("is_sql_translatable") is not False:
        return False
    reason = str(answer.get("untranslatable_reason") or "").strip().lower()
    if reason not in {"business_ambiguity", "model_uncertain"}:
        return False
    query = state.query_input
    # BIRD evidence is carried through instructions; metric_context is the
    # other authoritative source that can resolve a model's uncertainty.
    return bool(
        (query.instructions and query.instructions.strip())
        or (state.metric_context and state.metric_context.strip())
    )


def _semantic_retry_feedback(answer: Mapping[str, Any]) -> str:
    """Bounded correction prompt for an ambiguity/uncertainty recheck."""

    reason = _safe_text(answer.get("untranslatable_reason"), 64)
    missing = _safe_text(answer.get("missing_information"), 512)
    ambiguities = _safe_text(answer.get("ambiguities"), 512)
    return (
        "Perform one semantic recheck using the authoritative instructions or "
        "metric context supplied in this request. The previous classification "
        f"was {reason or 'uncertain'}; do not treat that label as final. "
        "Verify whether the existing schema and evidence already suffice. If "
        "they do, set is_sql_translatable=true and produce one valid SQL query "
        "using only supplied tables/columns. If they do not, keep the precise "
        "reason: schema_gap only with generic retrieval descriptions, "
        "business_ambiguity for unresolved business meaning, unsupported for an "
        "out-of-scope operation, and model_uncertain only when classification "
        "still cannot be made. Do not output guessed SQL. Previous missing "
        f"information: {missing[:512]}. Previous ambiguities: {ambiguities[:512]}. "
        "Return one complete structured object only."
    )


def _safe_table_names(rows: Any, *, limit: int = 32) -> list[str]:
    """Return bounded table labels for retrieval diagnostics.

    Table names are useful when diagnosing a missed bridge table, but event
    payloads must never contain the complete schema rows.  Keep a small,
    identifier-only allow-list and truncate each label before it crosses the
    delivery/provider boundary.
    """

    names: list[str] = []
    for row in _table_rows(rows):
        name = _table_name(row)
        if not name:
            continue
        safe_name = _safe_text(name, 128)
        if safe_name and safe_name not in names:
            names.append(safe_name)
        if len(names) >= limit:
            break
    return names


def _summary_count(summary: Mapping[str, Any], key: str) -> int:
    """Parse a bounded non-negative retrieval counter."""

    value = summary.get(key)
    if isinstance(value, bool):
        return 0
    try:
        value = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(value, 10_000))


def _bounded_hint_names(value: Any, *, limit: int = 32) -> list[str]:
    """Normalize a model-provided table-name list without trusting it."""

    if isinstance(value, str):
        values = value.replace("\n", ",").split(",")
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return []
    names: list[str] = []
    seen: set[str] = set()
    for value_item in values:
        if isinstance(value_item, Mapping):
            continue
        name = _safe_text(value_item, 128).strip()
        key = name.casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
        if len(names) >= max(0, limit):
            break
    return names


def _normalize_unlikely_relevant_tables(
    answer: Mapping[str, Any],
    tables: list[Any],
    *,
    max_pruned: int = 3,
    min_retained: int = 3,
) -> tuple[list[str], list[str], list[str]]:
    """Validate the optional V2 soft-pruning hint against real schema rows.

    Returns ``(requested_names, accepted_names, retained_names)``.  Names in
    the latter two lists use the canonical spelling from the supplied schema;
    matching and de-duplication are case-insensitive.  ``tables_used`` is a
    hard exclusion because a model should never prune a table it says is part
    of the requested query.  Pruning is disabled when it would leave fewer
    than ``min_retained`` real tables (including when the current schema is
    already smaller than that floor).
    """

    requested = _bounded_hint_names(
        answer.get("unlikely_relevant_tables"), limit=max(0, max_pruned),
    )
    current_by_key: dict[str, str] = {}
    for row in _table_rows(tables):
        name = _table_name(row)
        if name:
            current_by_key.setdefault(name.casefold(), name)
    current_names = list(current_by_key.values())
    used_keys = {
        name.casefold()
        for name in _bounded_hint_names(answer.get("tables_used"), limit=64)
    }
    allowed_count = min(
        max(0, max_pruned),
        max(0, len(current_names) - max(0, min_retained)),
    )
    if allowed_count <= 0:
        return requested, [], current_names
    accepted: list[str] = []
    accepted_keys: set[str] = set()
    for hint in requested:
        key = hint.casefold()
        canonical = current_by_key.get(key)
        if canonical is None or key in used_keys or key in accepted_keys:
            continue
        accepted.append(canonical)
        accepted_keys.add(key)
        if len(accepted) >= allowed_count:
            break
    retained = [name for name in current_names if name.casefold() not in accepted_keys]
    return requested, accepted, retained


class AnalysisAndReplanStage:  # pylint: disable=too-many-instance-attributes
    """Run analysis, then bounded schema re-exploration when needed.

    The stage accepts either an analyzer instance (with ``get_analysis`` or
    ``analyze``), a plain callable, or an injected factory.  It deliberately
    owns no model client and does not call the online Text2SQL generator.
    """

    name = "analysis"

    def __init__(  # pylint: disable=too-many-arguments
        self,
        analyzer: Any = None,
        schema_finder: Any = None,
        *,
        analyzer_factory: Any = None,
        factory: Any = None,
        normalize_descriptions_fn: Callable[..., Any] = normalize_descriptions,
        merge_table_results_fn: Callable[..., Any] = merge_table_results,
        apply_schema_budget_fn: Callable[..., Any] = apply_schema_budget,
        followup_generator: Any = None,
        best_effort_generator: Any = None,
        best_effort_enabled: Optional[bool] = None,
        max_rounds: int = 3,
        timeout_seconds: Optional[float] = None,
        delivery_sink: Optional[DeliveryEventSink] = None,
    ):
        if max_rounds < 0:
            raise ValueError("max_rounds must be non-negative")
        self.analyzer = analyzer
        self.schema_finder = schema_finder
        self.analyzer_factory = analyzer_factory or factory
        self.normalize_descriptions = normalize_descriptions_fn
        self.merge_table_results = merge_table_results_fn
        self.apply_schema_budget = apply_schema_budget_fn
        self.followup_generator = followup_generator
        self.best_effort_generator = best_effort_generator
        self.best_effort_enabled = (
            bool(getattr(Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False))
            if best_effort_enabled is None else bool(best_effort_enabled)
        )
        self.max_rounds = max_rounds
        self.timeout_seconds = timeout_seconds
        self.delivery_sink = delivery_sink

    async def _make_analyzer(
        self, context: QueryExecutionContext, state: PipelineState,
    ) -> Any:
        del context
        if self.analyzer_factory is None:
            if self.analyzer is None:
                raise ValueError("analysis dependency is unavailable")
            return self.analyzer
        return await _with_timeout(
            _invoke(
                self.analyzer_factory,
                {
                    "state": state,
                    "query_input": state.query_input,
                    "question": state.query_input.question,
                },
                (state,),
                methods=("create", "build"),
            ),
            self.timeout_seconds,
        )

    async def _analyze(
        self,
        analyzer: Any,
        state: PipelineState,
        tables: list[Any],
        *,
        retry_feedback: Optional[str] = None,
    ) -> dict[str, Any]:
        query = state.query_input
        database = state.database_context
        values = {
            "user_query": query.question,
            "question": query.question,
            "query": query.question,
            "combined_tables": tables,
            "tables": tables,
            "schema_tables": tables,
            "db_description": database.db_description if database else "",
            "database_description": database.db_description if database else "",
            "instructions": query.instructions,
            "memory_context": state.memory_context,
            "database_type": database.database_type if database else None,
            "db_type": database.database_type if database else None,
            "user_rules_spec": database.user_rules if database else None,
            "user_rules": database.user_rules if database else None,
            "metric_context": state.metric_context,
            "semantic_context": _deep_thaw(state.semantic_context),
            "state": state,
            "retry_feedback": retry_feedback,
        }
        fallback = (
            query.question,
            tables,
            database.db_description if database else "",
            query.instructions,
            state.memory_context,
            database.database_type if database else None,
            database.user_rules if database else None,
            state.metric_context,
            retry_feedback,
        )
        result = await _with_timeout(
            _invoke(analyzer, values, fallback, methods=("get_analysis", "analyze", "run")),
            self.timeout_seconds,
        )
        return _as_mapping(result)

    async def _find_supplementary(
        self,
        state: PipelineState,
        descriptions: Mapping[str, Any],
        tables: list[Any],
        *,
        include_neighbor: bool = False,
    ) -> tuple[list[Any], dict[str, Any]]:
        if self.schema_finder is None:
            return [], {}
        query = state.query_input
        database = state.database_context
        history = tuple(query.chat_history) + (query.question,)
        values = {
            "graph_id": state.namespaced_graph_id,
            "namespaced_graph_id": state.namespaced_graph_id,
            "queries_history": list(history),
            "question_history": list(history),
            "db_description": database.db_description if database else None,
            "descriptions": descriptions,
            "tables": tables,
            "existing_tables": tables,
            "include_neighbor": include_neighbor,
            "return_evidence": True,
            "state": state,
        }
        result = await _with_timeout(
            _invoke(
                self.schema_finder,
                values,
                (state.namespaced_graph_id, list(history),
                 database.db_description if database else None, descriptions),
                methods=("find", "search", "retrieve"),
            ),
            self.timeout_seconds,
        )
        summary_method = getattr(result, "safe_metadata", None)
        summary = summary_method() if callable(summary_method) else {}
        return _table_rows(result), summary

    @staticmethod
    def _rebudget_merged_schema(
        tables: list[Any],
        summary: Mapping[str, Any] | None,
        new_names: list[str],
    ) -> tuple[list[Any], bool, dict[str, Any]]:
        """Apply the one prompt budget after same-table/schema merging.

        ``retrieve_schema_v2`` budgets each retrieval result independently,
        while this stage merges that result with the already selected schema.
        Concatenating two individually-valid results can therefore exceed the
        global character/column limits (especially when a wide table gains
        columns on the second pass).  Reuse the retrieval layer's bounded
        allocator once more on the merged rows and carry its diagnostics into
        the replan trace.  The dynamic import keeps the legacy graph facade
        independent from Pipeline V2 at module-import time.
        """

        from api.retrieval.service import _apply_prompt_budget  # pylint: disable=import-outside-toplevel

        retrieval = summary if isinstance(summary, Mapping) else {}
        connector_names: set[str] = set()
        ranked = retrieval.get("ranked_tables", ())
        if isinstance(ranked, (list, tuple)):
            for item in ranked[:64]:
                if not isinstance(item, Mapping):
                    continue
                roles = item.get("roles", ())
                if isinstance(roles, str):
                    roles = (roles,)
                if "connector" in (roles or ()):
                    name = _table_name(item)
                    if name:
                        connector_names.add(name)

        protected_columns: dict[str, list[str]] = {}
        raw_protected = retrieval.get("protected_columns_by_table")
        if isinstance(raw_protected, Mapping):
            for table, columns in list(raw_protected.items())[:64]:
                if not table:
                    continue
                values = [columns] if isinstance(columns, str) else columns or ()
                safe_values = [
                    str(column).strip() for column in values
                    if str(column).strip()
                ][:32]
                if safe_values:
                    protected_columns[str(table)] = safe_values
        # Older retrieval summaries expose only flattened refs.  Reconstruct
        # the mapping so the same allocator can protect those concrete hits.
        if not protected_columns:
            refs = retrieval.get("protected_column_refs") or ()
            if isinstance(refs, str):
                refs = (refs,)
            for ref in refs or ():
                text = str(ref).strip()
                if "." not in text:
                    continue
                table, column = text.split(".", 1)
                if table and column:
                    protected_columns.setdefault(table, []).append(column)

        try:
            budget_result = _apply_prompt_budget(
                _table_rows(tables),
                connector_names,
                protected_table_names=(
                    list(new_names)
                    + [table for table in protected_columns if table]
                ),
                protected_columns_by_table=protected_columns,
                return_diagnostics=True,
            )
        except (TypeError, ValueError):
            # The production allocator has the signature above.  Keep the
            # injected/legacy pipeline usable if a downstream deployment
            # temporarily supplies an older helper; the next retrieval call
            # still applies its own budget.
            return _table_rows(tables), False, {}

        if isinstance(budget_result, tuple) and len(budget_result) == 3:
            rows, truncated, diagnostics = budget_result
            safe_diagnostics = dict(diagnostics) if isinstance(diagnostics, Mapping) else {}
        else:
            rows, truncated = budget_result
            safe_diagnostics = {}
        safe_diagnostics["prompt_budget_truncated"] = bool(truncated)
        return _table_rows(rows), bool(truncated), safe_diagnostics

    @staticmethod
    def _replan_payload(
        *,
        source: str,
        round_no: int,
        descriptions: Optional[Mapping[str, Any]],
        returned_tables: Any,
        new_names: list[str],
        new_column_refs: Optional[list[str]] = None,
        total_tables: Any,
        before_fingerprint: str,
        after_fingerprint: str,
        answer: Optional[Mapping[str, Any]],
        summary: Optional[Mapping[str, Any]] = None,
        termination_reason: Optional[str] = None,
        fingerprint_seen: bool = False,
        neighbor_fallback_attempted: bool = False,
        neighbor_fallback_used: bool = False,
        pruning_requested_names: Optional[list[str]] = None,
        pruning_accepted_names: Optional[list[str]] = None,
        retained_original_names: Optional[list[str]] = None,
        schema_progress_type: Optional[str] = None,
        analysis_contract_retry_used: bool = False,
        semantic_retry_used: bool = False,
    ) -> dict[str, Any]:
        """Build one bounded, source-aware re-planning observation.

        The payload intentionally contains only counts, bounded identifier
        labels and opaque fingerprints.  Prompt text, complete schema rows
        and SQL are never copied into this diagnostic record.
        """

        retrieval = summary if isinstance(summary, Mapping) else {}
        table_descriptions = descriptions.get("tables", []) if descriptions else []
        column_descriptions = descriptions.get("columns", []) if descriptions else []
        description_count = len(table_descriptions or ()) + len(column_descriptions or ())
        candidate_names = _safe_table_names(returned_tables)
        if not candidate_names:
            ranked = retrieval.get("ranked_tables", [])
            if isinstance(ranked, (list, tuple)):
                for item in ranked[:32]:
                    if isinstance(item, Mapping):
                        name = item.get("table_name") or item.get("name")
                        if name:
                            safe_name = _safe_text(name, 128)
                            if safe_name and safe_name not in candidate_names:
                                candidate_names.append(safe_name)
        candidate_counts = retrieval.get("candidate_counts", {})
        seed_count = 0
        if isinstance(candidate_counts, Mapping):
            for route, value in candidate_counts.items():
                if str(route) in {
                    "table_vector", "column_parent", "raw_query",
                    "raw_query_column", "replan_table", "replan_column",
                }:
                    seed_count += _summary_count(candidate_counts, str(route))
        if not seed_count:
            seed_count = len(candidate_names)
        after = after_fingerprint or _schema_fingerprint(_table_rows(total_tables))
        before = before_fingerprint or ""
        changed = bool(after) and after != before
        reason = (
            termination_reason
            if termination_reason in _REPLAN_TERMINATION_REASONS else None
        )
        requested_pruning = [
            _safe_text(name, 128)
            for name in (pruning_requested_names or [])[:3]
            if _safe_text(name, 128)
        ]
        accepted_pruning = [
            _safe_text(name, 128)
            for name in (pruning_accepted_names or [])[:3]
            if _safe_text(name, 128)
        ]
        retained_original = [
            _safe_text(name, 128)
            for name in (retained_original_names or [])[:32]
            if _safe_text(name, 128)
        ]
        matched_column_refs = _safe_column_refs(
            retrieval.get("matched_column_refs")
            or retrieval.get("protected_column_refs")
        )
        protected_column_refs = _safe_column_refs(
            retrieval.get("protected_column_refs")
        )
        dropped_protected_column_refs = _safe_column_refs(
            retrieval.get("dropped_protected_column_refs")
        )
        safe_new_column_refs = _safe_column_refs(new_column_refs or [])
        if not matched_column_refs:
            ranked_items = retrieval.get("ranked_tables", [])
            if isinstance(ranked_items, (list, tuple)):
                for item in ranked_items[:64]:
                    if not isinstance(item, Mapping):
                        continue
                    table_name = _safe_text(item.get("table_name"), 96)
                    for column in item.get("matched_columns", ()) or ():
                        ref = _safe_column_refs([f"{table_name}.{column}"])
                        matched_column_refs.extend(ref)
                        if len(matched_column_refs) >= 128:
                            break
                    if len(matched_column_refs) >= 128:
                        break
        progress_type = schema_progress_type or _schema_progress_type(
            new_names, safe_new_column_refs,
        )
        answer_reason = answer.get("untranslatable_reason") if answer else None
        payload = {
            "source": _safe_text(source, 64),
            "round": max(0, int(round_no)),
            "description_count": max(0, min(description_count, 10_000)),
            "table_description_count": max(0, min(len(table_descriptions or ()), 10_000)),
            "column_description_count": max(0, min(len(column_descriptions or ()), 10_000)),
            "seed_count": max(0, min(seed_count, 10_000)),
            "returned_table_count": len(_table_rows(returned_tables)),
            "new_table_count": len(new_names),
            # Preserve the established producer/adapter alias.
            "num_new_tables": len(new_names),
            "total_table_count": len(_table_rows(total_tables)),
            "final_schema_table_names": _safe_table_names(total_tables),
            "candidate_table_names": candidate_names,
            "returned_table_names": list(candidate_names),
            "new_tables": list(candidate_name for candidate_name in (
                _safe_text(name, 128) for name in new_names
            ) if candidate_name),
            "new_table_names": list(candidate_name for candidate_name in (
                _safe_text(name, 128) for name in new_names
            ) if candidate_name),
            "new_column_refs": safe_new_column_refs,
            "new_column_count": len(safe_new_column_refs),
            "matched_column_refs": matched_column_refs[:128],
            "protected_column_refs": protected_column_refs[:128],
            "dropped_protected_column_refs": dropped_protected_column_refs[:128],
            "prompt_budget_truncated": bool(retrieval.get("prompt_budget_truncated")),
            "schema_progress_type": progress_type,
            "schema_fingerprint_before": before,
            "schema_fingerprint_after": after,
            "schema_fingerprint_changed": changed,
            "schema_fingerprint_seen": bool(fingerprint_seen),
            "is_sql_translatable": bool(answer.get("is_sql_translatable")) if answer else False,
            "untranslatable_reason": (
                _safe_text(answer_reason, 64) if answer_reason else None
            ),
            "analysis_contract_retry_used": bool(analysis_contract_retry_used),
            "semantic_retry_used": bool(semantic_retry_used),
            "retrieval_version": _safe_text(retrieval.get("retrieval_version"), 64)
            if retrieval.get("retrieval_version") else None,
            "neighbor_fallback_attempted": bool(neighbor_fallback_attempted),
            "neighbor_fallback_used": bool(neighbor_fallback_used),
            "pruning_requested_count": len(requested_pruning),
            "pruning_accepted_count": len(accepted_pruning),
            "pruning_accepted_table_names": accepted_pruning,
            "retained_original_table_names": retained_original,
            "termination_reason": reason,
            # ``stop_reason`` is a stable report-facing alias used by older
            # diagnostics consumers.
            "stop_reason": reason,
        }
        return {key: value for key, value in payload.items() if value is not None}

    @staticmethod
    def _record_replan_trace(
        context: QueryExecutionContext,
        payload: Mapping[str, Any],
    ) -> None:
        """Retain and publish one safe re-planning observation."""

        records = context.trace.metadata.setdefault("analysis_replans", [])
        if isinstance(records, list):
            records.append(dict(payload))
            context.trace.record_metric("analysis_replan_count", float(len(records)))
        # The provider boundary applies another defensive sanitizer.  This
        # call is intentionally separate from client delivery so local logs
        # and in-memory providers see the same bounded diagnostics.
        safe_record_event(context, "analysis_replan", dict(payload))

    async def _emit_replan_event(
        self,
        context: QueryExecutionContext,
        payload: Mapping[str, Any],
        *,
        message: Optional[str] = None,
    ) -> None:
        """Publish a bounded re-planning observation on both trace channels."""

        self._record_replan_trace(context, payload)
        delivered = dict(payload)
        if message:
            delivered["message"] = _safe_text(message, 512)
        await _emit_delivery(
            self.delivery_sink, context, "schema_reexploration", self.name,
            delivered,
        )

    async def _remember_failed(self, analyzer: Any, answer: Mapping[str, Any]) -> None:
        callback = getattr(analyzer, "remember_failed_analysis", None)
        if not callable(callback):
            return
        try:
            await _invoke(callback, {"analysis": answer, "answer": answer}, (answer,))
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            # The compact memory write is advisory; a failed write should not
            # expose model internals or discard the already retrieved schema.
            return

    async def _followup(self, state: PipelineState, answer: Mapping[str, Any]) -> str:
        if self.followup_generator is None:
            return "Could you clarify the missing information in your question?"
        query = state.query_input
        result = await _with_timeout(
            _invoke(
                self.followup_generator,
                {
                    "user_question": query.question,
                    "question": query.question,
                    "analysis_result": answer,
                    "analysis": answer,
                    "state": state,
                },
                (query.question, answer),
                methods=("generate_follow_up_question", "generate", "run"),
            ),
            self.timeout_seconds,
        )
        return _safe_text(result, 2000) or "Could you clarify the missing information in your question?"

    @staticmethod
    def _has_real_schema(tables: list[Any]) -> bool:
        return has_real_schema(tables)

    @staticmethod
    def _fallback_failure_summary(
        answer: Optional[Mapping[str, Any]], failure: Optional[BaseException], reason: str,
    ) -> str:
        details = {
            "reason": reason,
            "failure_type": type(failure).__name__ if failure is not None else "analysis_not_translatable",
            "failure_code": getattr(failure, "code", None),
            "is_sql_translatable": bool(answer.get("is_sql_translatable")) if answer else False,
            "missing_information": _safe_text(answer.get("missing_information", ""), 512)
            if answer else "",
            "ambiguities": _safe_text(answer.get("ambiguities", ""), 512)
            if answer else "",
        }
        return json.dumps(details, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _fallback_answer(
        result: BestEffortSqlResult, tables: list[Any], *, reason: str,
    ) -> dict[str, Any]:
        return {
            "is_sql_translatable": True,
            "untranslatable_reason": None,
            "query_analysis": "Best-effort read-only SQL candidate after analysis recovery.",
            "explanation": "A bounded fallback candidate was generated from the selected schema.",
            "sql_query": result.sql_query,
            "tables_used": [
                _table_name(row) for row in tables if _table_name(row)
            ],
            "missing_information": [],
            "ambiguities": [],
            "table_descriptions": [],
            "column_descriptions": [],
            "instructions_comments": [f"analysis_fallback:{reason}"],
            "confidence": 0.05,
            "analysis_contract_retry_used": False,
            "semantic_retry_used": False,
        }

    async def _best_effort(
        self,
        context: QueryExecutionContext,
        state: PipelineState,
        tables: list[Any],
        answer: Optional[Mapping[str, Any]],
        *,
        reason: str,
        failure: Optional[BaseException] = None,
    ) -> Optional[tuple[dict[str, Any], str]]:
        """Try model/recovery fallback; retain any probe as diagnostics only."""

        if (
            not self.best_effort_enabled
            or not read_only_question_allowed(state.query_input.question)
            or not self._has_real_schema(tables)
        ):
            return None
        # Best-effort SQL is a recovery mechanism for provider/schema failures,
        # not a license to guess through an explicit business ambiguity,
        # unsupported operation, or unresolved model uncertainty.
        reason_code = str((answer or {}).get("untranslatable_reason") or "").lower()
        if reason_code in {"business_ambiguity", "unsupported", "model_uncertain"}:
            return None
        database = state.database_context
        dialect = (
            (database.dialect or database.database_type)
            if database else "mysql"
        )
        generator = self.best_effort_generator or BestEffortSqlGenerator()
        request = BestEffortSqlRequest(
            question=_safe_text(state.query_input.question, 2_048),
            instructions=_safe_text(state.query_input.instructions, 2_000)
            if state.query_input.instructions else "",
            schema_text=schema_text_from_rows(tables),
            dialect=_safe_text(dialect, 32),
            failure_summary=self._fallback_failure_summary(answer, failure, reason),
            known_tables=tuple(
                _table_name(row) for row in tables if _table_name(row)
            ),
            known_columns=known_column_names(tables),
        )
        method = "model"
        attempts = 0
        sql = ""
        supplied_deterministic_probe = False
        try:
            value = await _with_timeout(
                _invoke(
                    generator,
                    {
                        "request": request,
                        "question": request.question,
                        "instructions": request.instructions,
                        "schema_text": request.schema_text,
                        "dialect": request.dialect,
                        "failure_summary": request.failure_summary,
                        "state": state,
                    },
                    (request,),
                    methods=("generate", "run"),
                ),
                self.timeout_seconds,
            )
            if isinstance(value, BestEffortSqlResult):
                sql = value.sql_query
                method = value.method
                attempts = value.attempts
                supplied_deterministic_probe = bool(value.deterministic_probe)
            elif isinstance(value, Mapping):
                sql = str(value.get("sql_query") or value.get("sql") or "").strip()
                method = _safe_text(value.get("method") or "model", 32)
                attempts = max(0, int(value.get("attempts") or 0))
                supplied_deterministic_probe = bool(value.get("deterministic_probe"))
            else:
                sql = str(getattr(value, "sql_query", value) or "").strip()
                method = _safe_text(getattr(value, "method", "model"), 32)
                attempts = max(0, int(getattr(value, "attempts", 0) or 0))
                supplied_deterministic_probe = bool(
                    getattr(value, "deterministic_probe", False)
                )
            supplied_deterministic_probe = (
                supplied_deterministic_probe or method == "deterministic_probe"
            )
            if supplied_deterministic_probe:
                # A custom generator may still return the legacy probe marker;
                # do not allow it to cross the stage's final-answer boundary.
                sql = ""
            if sql:
                sql = validate_read_only_sql(
                    sql, dialect,
                    known_table_names(tables),
                    known_column_names(tables),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # fallback is advisory and fails closed
            diagnostics = getattr(generator, "last_diagnostics", None)
            if isinstance(exc, BestEffortSqlError):
                diagnostics = {
                    "attempts": exc.attempts,
                }
            if isinstance(diagnostics, Mapping):
                try:
                    attempts = max(0, int(diagnostics.get("attempts") or 0))
                except (TypeError, ValueError):
                    attempts = 0
            sql = ""

        # A deterministic probe is useful for diagnosing whether a concrete
        # table/column is available, but it is not a semantic answer.  Keep
        # only the bounded availability flag; never execute or expose its SQL.
        diagnostic_probe_available = bool(
            not sql and deterministic_schema_probe(tables, dialect)
        )
        deterministic = False

        if method not in {"model", "recovered"}:
            method = "model"
        # Keep the historical zero-round alias for callers that used the old
        # generic fallback reason, while exposing the precise state-machine
        # value in ``termination_reason`` for new tracing/reporting code.
        legacy_reason = (
            "replan_exhausted"
            if reason == "max_rounds_exhausted" and self.max_rounds <= 0
            else reason
        )
        payload = {
            "reason": _safe_text(legacy_reason, 64),
            "termination_reason": (
                _safe_text(reason, 64)
                if reason in _REPLAN_TERMINATION_REASONS else None
            ),
            "legacy_reason": (
                "replan_exhausted"
                if legacy_reason != reason else None
            ),
            "source": "fallback",
            "method": _safe_text(method, 32),
            "attempts": attempts,
            "best_effort_attempts": attempts,
            "sql_signature": _sql_signature(sql) if sql else "",
            "deterministic_probe": deterministic,
            "diagnostic_probe_available": diagnostic_probe_available,
            "best_effort_status": "success" if sql else "failed",
            "best_effort_failure_code": (
                getattr(failure, "code", None) if not sql and failure is not None
                else getattr(generator, "last_diagnostics", {}).get("reason")
                if not sql and isinstance(getattr(generator, "last_diagnostics", None), Mapping)
                else None
            ),
            "status": "success" if sql else "failed",
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        # Keep the request trace useful even when no delivery sink is enabled.
        # Only the bounded provenance payload is retained; SQL is represented
        # by its opaque signature and is never copied into trace metadata.
        trace_fallbacks = context.trace.metadata.setdefault(
            "analysis_fallbacks", [],
        )
        if isinstance(trace_fallbacks, list):
            trace_fallbacks.append(dict(payload))
            context.trace.record_metric(
                "analysis_fallback_count", float(len(trace_fallbacks)),
            )
        safe_record_event(context, "analysis_fallback", payload)
        await _emit_delivery(
            self.delivery_sink, context, "analysis_fallback", self.name, payload,
        )
        if not sql:
            return None
        result = BestEffortSqlResult(
            sql_query=sql, method=method, attempts=attempts,
            deterministic_probe=deterministic,
        )
        return fallback_analysis_result(result, tables, reason=reason), method

    @staticmethod
    def _budget(
        fn: Callable[..., Any], merged: list[Any], new_names: list[str], round_no: int,
    ) -> tuple[list[Any], bool]:
        try:
            result = fn(merged, mark_new=new_names, round_no=round_no)
        except TypeError:
            result = fn(merged)
        if isinstance(result, tuple) and len(result) == 2:
            return _table_rows(result[0]), bool(result[1])
        return _table_rows(result), False

    async def run(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        self, context: QueryExecutionContext, value: Any,
    ) -> StageResult[PipelineState]:
        state = _state_value(value)
        if state is None:
            return StageResult.failed(
                _error("invalid_stage_input", self.name, "Analysis input is invalid"),
                stage=self.name,
            )
        tables = _table_rows(_deep_thaw(state.raw_schema_tables))
        used: set[str] = set()
        supplementary_tables: list[str] = []
        neighbor_fallback_used = False
        neighbor_fallback_attempted = False
        schema_fingerprints = [_schema_fingerprint(tables)]
        retrieval_summary = dict(_deep_thaw(state.retrieval_summary))
        replanning_rounds = 0
        replanning_reason: Optional[str] = None
        replanning_source: Optional[str] = None
        last_replan_payload: dict[str, Any] = {}
        analyzer = None
        fallback_result: Optional[tuple[dict[str, Any], str]] = None
        semantic_retry_used = False

        async def _maybe_semantic_recheck(current: Mapping[str, Any]) -> dict[str, Any]:
            """Spend the single shared business retry slot when eligible."""

            nonlocal semantic_retry_used
            if semantic_retry_used or not _semantic_retry_required(current, state):
                return dict(current)
            # AnalysisAgent reports a contract correction in-band.  It already
            # consumed the one business correction slot, so do not multiply
            # that call with a second semantic retry.
            if current.get("analysis_contract_retry_used"):
                return dict(current)
            semantic_retry_used = True
            try:
                retried = await self._analyze(
                    analyzer,
                    state,
                    tables,
                    retry_feedback=_semantic_retry_feedback(current),
                )
                retried["semantic_retry_used"] = True
                return retried
            except asyncio.CancelledError:
                raise
            except Exception:
                # A semantic recheck is advisory.  Keep the validated first
                # answer and let the normal follow-up/fallback boundary decide
                # the terminal state; never fabricate SQL on retry failure.
                return dict(current)

        try:
            analyzer = await self._make_analyzer(context, state)
            try:
                answer = await self._analyze(analyzer, state, tables)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                fallback_result = await self._best_effort(
                    context, state, tables, None,
                    reason="analysis_error", failure=exc,
                )
                if fallback_result is None:
                    raise
                answer = fallback_result[0]
            answer = await _maybe_semantic_recheck(answer)
            for round_no in range(1, self.max_rounds + 1):
                if bool(answer.get("is_sql_translatable")):
                    break
                descriptions = self.normalize_descriptions(answer, used)
                pruning_requested_names: list[str] = []
                pruning_accepted_names: list[str] = []
                retained_original_names: list[str] = []
                retrieval_tables = tables
                if descriptions:
                    (
                        pruning_requested_names,
                        pruning_accepted_names,
                        retained_original_names,
                    ) = _normalize_unlikely_relevant_tables(answer, tables)
                    accepted_keys = {
                        name.casefold() for name in pruning_accepted_names
                    }
                    retrieval_tables = [
                        row for row in tables
                        if (
                            not _table_name(row)
                            or _table_name(row).casefold() not in accepted_keys
                        )
                    ]
                if not descriptions:
                    replanning_reason = "no_rewrite_descriptions"
                    replanning_source = "rewrite_retrieval"
                    last_replan_payload = self._replan_payload(
                        source=replanning_source,
                        round_no=round_no,
                        descriptions=descriptions,
                        returned_tables=[],
                        new_names=[],
                        total_tables=tables,
                        before_fingerprint=_schema_fingerprint(tables),
                        after_fingerprint=_schema_fingerprint(tables),
                        answer=answer,
                        summary=retrieval_summary,
                        termination_reason=replanning_reason,
                        neighbor_fallback_attempted=neighbor_fallback_attempted,
                        neighbor_fallback_used=neighbor_fallback_used,
                    )
                    # Keep this early-exit diagnostic in the internal trace;
                    # the existing SQL event below carries the same bounded
                    # reason for clients/evaluation adapters.
                    self._record_replan_trace(context, last_replan_payload)
                    break
                previous_fingerprint = _schema_fingerprint(tables)
                try:
                    new_tables, round_summary = await self._find_supplementary(
                        state, descriptions, retrieval_tables,
                    )
                except asyncio.CancelledError:  # pylint: disable=try-except-raise
                    raise
                except Exception:  # pylint: disable=broad-exception-caught
                    # A failed optional re-search stops replanning and leaves
                    # the analyzer's current answer available for fallback or
                    # follow-up.  Preserve this as a technical retrieval
                    # failure instead of reporting generic exhaustion.
                    replanning_reason = "supplementary_retrieval_error"
                    replanning_source = "rewrite_retrieval"
                    last_replan_payload = self._replan_payload(
                        source=replanning_source,
                        round_no=round_no,
                        descriptions=descriptions,
                        returned_tables=[],
                        new_names=[],
                        total_tables=tables,
                        before_fingerprint=previous_fingerprint,
                        after_fingerprint=previous_fingerprint,
                        answer=answer,
                        summary=retrieval_summary,
                        termination_reason=replanning_reason,
                        neighbor_fallback_attempted=neighbor_fallback_attempted,
                        neighbor_fallback_used=neighbor_fallback_used,
                        pruning_requested_names=pruning_requested_names,
                        pruning_accepted_names=pruning_accepted_names,
                        retained_original_names=retained_original_names,
                    )
                    await self._emit_replan_event(
                        context,
                        last_replan_payload,
                        message=(
                            f"Step 1b: Schema re-exploration failed (round "
                            f"{round_no}/{self.max_rounds})"
                        ),
                    )
                    break
                existing = {
                    name.casefold()
                    for row in tables
                    if (name := _table_name(row))
                }
                new_names = []
                new_name_keys: set[str] = set()
                for row in new_tables:
                    name = _table_name(row)
                    name_key = name.casefold() if name else ""
                    if name and name_key not in existing and name_key not in new_name_keys:
                        new_names.append(name)
                        new_name_keys.add(name_key)
                new_column_refs = _new_column_refs(tables, new_tables)
                progress_type = _schema_progress_type(new_names, new_column_refs)
                # A V2 retrieval may return an existing wide table with only
                # newly matched columns.  Detect progress against the full
                # current schema, then merge the fresh result into the
                # retrieval view.  This makes a model-confirmed soft-prune
                # effective only when retrieval actually contributes a new
                # table/column.  If it contributes nothing, the full current
                # schema is retained below and the prune cannot silently
                # shrink the next Analysis context.
                merge_base = retrieval_tables if progress_type else tables
                merged = self.merge_table_results(merge_base, new_tables)
                rewrite_payload = self._replan_payload(
                    source="rewrite_retrieval",
                    round_no=round_no,
                    descriptions=descriptions,
                    returned_tables=new_tables,
                    new_names=new_names,
                    new_column_refs=new_column_refs,
                    total_tables=merged if (new_names or new_column_refs) else tables,
                    before_fingerprint=previous_fingerprint,
                    after_fingerprint=_schema_fingerprint(_table_rows(merged)),
                    answer=answer,
                    summary=round_summary,
                    neighbor_fallback_attempted=neighbor_fallback_attempted,
                    neighbor_fallback_used=neighbor_fallback_used,
                    pruning_requested_names=pruning_requested_names,
                    pruning_accepted_names=pruning_accepted_names,
                    retained_original_names=retained_original_names,
                    schema_progress_type=progress_type,
                    analysis_contract_retry_used=bool(
                        answer.get("analysis_contract_retry_used")
                    ),
                    semantic_retry_used=semantic_retry_used,
                )
                if not new_names and not new_column_refs:
                    # ``used`` means that at least one neighbor survived
                    # retrieval.  A failed/empty fallback is still an
                    # attempted fallback and must not be retried on the next
                    # Analysis round.
                    rewrite_payload["termination_reason"] = "no_schema_progress"
                    rewrite_payload["stop_reason"] = "no_schema_progress"
                    last_replan_payload = rewrite_payload
                    await self._emit_replan_event(
                        context,
                        rewrite_payload,
                        message=(
                            f"Step 1b: Re-exploring schema (round {round_no}/"
                            f"{self.max_rounds}) - rewrite found no new schema element(s)"
                        ),
                    )
                    if neighbor_fallback_attempted:
                        replanning_reason = "neighbor_no_schema_progress"
                        replanning_source = "neighbor"
                        last_replan_payload = self._replan_payload(
                            source=replanning_source,
                            round_no=round_no,
                            descriptions=descriptions,
                            returned_tables=[],
                            new_names=[],
                            total_tables=tables,
                            before_fingerprint=previous_fingerprint,
                            after_fingerprint=previous_fingerprint,
                            answer=answer,
                            summary=round_summary,
                            termination_reason=replanning_reason,
                            neighbor_fallback_attempted=neighbor_fallback_attempted,
                            neighbor_fallback_used=neighbor_fallback_used,
                            pruning_requested_names=pruning_requested_names,
                            pruning_accepted_names=pruning_accepted_names,
                            retained_original_names=retained_original_names,
                        )
                        await self._emit_replan_event(
                            context,
                            last_replan_payload,
                            message=(
                                f"Step 1b: Neighbor fallback found no new table(s) "
                                f"(round {round_no}/{self.max_rounds})"
                            ),
                        )
                        break
                    neighbor_fallback_attempted = True
                    try:
                        neighbor_tables, neighbor_summary = await self._find_supplementary(
                            state,
                            descriptions,
                            retrieval_tables,
                            include_neighbor=True,
                        )
                    except asyncio.CancelledError:  # pylint: disable=try-except-raise
                        raise
                    except Exception:  # pylint: disable=broad-exception-caught
                        replanning_reason = "supplementary_retrieval_error"
                        replanning_source = "neighbor"
                        last_replan_payload = self._replan_payload(
                            source=replanning_source,
                            round_no=round_no,
                            descriptions=descriptions,
                            returned_tables=[],
                            new_names=[],
                            total_tables=tables,
                            before_fingerprint=previous_fingerprint,
                            after_fingerprint=previous_fingerprint,
                            answer=answer,
                            summary={},
                            termination_reason=replanning_reason,
                            neighbor_fallback_attempted=neighbor_fallback_attempted,
                            neighbor_fallback_used=neighbor_fallback_used,
                            pruning_requested_names=pruning_requested_names,
                            pruning_accepted_names=pruning_accepted_names,
                            retained_original_names=retained_original_names,
                        )
                        await self._emit_replan_event(
                            context,
                            last_replan_payload,
                            message=(
                                f"Step 1b: Neighbor schema fallback failed "
                                f"(round {round_no}/{self.max_rounds})"
                            ),
                        )
                        break
                    neighbor_fallback_used = bool(
                        neighbor_summary.get("neighbor_fallback_used")
                    )
                    new_tables = neighbor_tables
                    round_summary = neighbor_summary
                    new_names = []
                    new_name_keys: set[str] = set()
                    for row in new_tables:
                        name = _table_name(row)
                        name_key = name.casefold() if name else ""
                        if name and name_key not in existing and name_key not in new_name_keys:
                            new_names.append(name)
                            new_name_keys.add(name_key)
                    new_column_refs = _new_column_refs(tables, new_tables)
                    progress_type = _schema_progress_type(new_names, new_column_refs)
                    merge_base = retrieval_tables if progress_type else tables
                    merged = self.merge_table_results(merge_base, new_tables)
                    if not new_names and not new_column_refs:
                        replanning_reason = "neighbor_no_schema_progress"
                        replanning_source = "neighbor"
                        last_replan_payload = self._replan_payload(
                            source=replanning_source,
                            round_no=round_no,
                            descriptions=descriptions,
                            returned_tables=new_tables,
                            new_names=[],
                            new_column_refs=[],
                            total_tables=tables,
                            before_fingerprint=previous_fingerprint,
                            after_fingerprint=_schema_fingerprint(_table_rows(merged)),
                            answer=answer,
                            summary=round_summary,
                            termination_reason=replanning_reason,
                            neighbor_fallback_attempted=neighbor_fallback_attempted,
                            neighbor_fallback_used=neighbor_fallback_used,
                            pruning_requested_names=pruning_requested_names,
                            pruning_accepted_names=pruning_accepted_names,
                            retained_original_names=retained_original_names,
                            schema_progress_type=None,
                            analysis_contract_retry_used=bool(
                                answer.get("analysis_contract_retry_used")
                            ),
                            semantic_retry_used=semantic_retry_used,
                        )
                        await self._emit_replan_event(
                            context,
                            last_replan_payload,
                            message=(
                                f"Step 1b: Neighbor fallback found no new schema element(s) "
                                f"(round {round_no}/{self.max_rounds})"
                            ),
                        )
                        break
                    replan_source = "neighbor"
                else:
                    replan_source = "rewrite_retrieval"
                if not new_names and not new_column_refs:
                    replanning_reason = "no_schema_progress"
                    replanning_source = "rewrite_retrieval"
                    rewrite_payload["termination_reason"] = replanning_reason
                    rewrite_payload["stop_reason"] = replanning_reason
                    last_replan_payload = rewrite_payload
                    await self._emit_replan_event(
                        context,
                        rewrite_payload,
                        message=(
                            f"Step 1b: Re-exploring schema (round {round_no}/"
                            f"{self.max_rounds}) - found no new schema element(s)"
                        ),
                    )
                    break
                replanning_rounds = round_no
                supplementary_tables.extend(new_names)
                tables, _truncated = self._budget(
                    self.apply_schema_budget, merged, new_names, round_no,
                )
                tables, prompt_truncated, budget_diagnostics = (
                    self._rebudget_merged_schema(tables, round_summary, new_names)
                )
                if budget_diagnostics:
                    round_summary = {
                        **dict(round_summary or {}),
                        **budget_diagnostics,
                    }
                fingerprint = _schema_fingerprint(tables)
                fingerprint_changed = bool(fingerprint) and fingerprint != previous_fingerprint
                fingerprint_seen = fingerprint in schema_fingerprints
                fingerprint_progress = fingerprint_changed and not fingerprint_seen
                replan_payload = self._replan_payload(
                    source=replan_source,
                    round_no=round_no,
                    descriptions=descriptions,
                    returned_tables=new_tables,
                    new_names=new_names,
                    new_column_refs=new_column_refs,
                    total_tables=tables,
                    before_fingerprint=previous_fingerprint,
                    after_fingerprint=fingerprint,
                    answer=answer,
                    summary=round_summary,
                    termination_reason=(
                        "schema_fingerprint_repeated"
                        if fingerprint_changed and fingerprint_seen
                        else "no_schema_progress"
                        if not fingerprint_changed else None
                    ),
                    fingerprint_seen=fingerprint_seen,
                    neighbor_fallback_attempted=neighbor_fallback_attempted,
                    neighbor_fallback_used=neighbor_fallback_used,
                    pruning_requested_names=pruning_requested_names,
                    pruning_accepted_names=pruning_accepted_names,
                    retained_original_names=retained_original_names,
                    schema_progress_type=progress_type,
                    analysis_contract_retry_used=bool(
                        answer.get("analysis_contract_retry_used")
                    ),
                    semantic_retry_used=semantic_retry_used,
                )
                last_replan_payload = replan_payload
                await self._emit_replan_event(
                    context,
                    replan_payload,
                    message=(
                        f"Step 1b: Re-exploring schema (round {round_no}/"
                        f"{self.max_rounds}) - found "
                        + (
                            f"{len(new_names)} additional table(s)"
                            if new_names else
                            f"{len(new_column_refs)} new column(s)"
                        )
                    ),
                )
                if not fingerprint_progress:
                    replanning_reason = (
                        "schema_fingerprint_repeated"
                        if fingerprint_changed and fingerprint_seen
                        else "no_schema_progress"
                    )
                    replanning_source = replan_source
                    last_replan_payload["termination_reason"] = replanning_reason
                    last_replan_payload["stop_reason"] = replanning_reason
                    break
                schema_fingerprints.append(fingerprint)
                if round_summary:
                    retrieval_summary = round_summary
                await self._remember_failed(analyzer, answer)
                try:
                    answer = await self._analyze(analyzer, state, tables)
                    answer = await _maybe_semantic_recheck(answer)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    fallback_result = await self._best_effort(
                        context, state, tables, answer,
                        reason="analysis_error", failure=exc,
                    )
                    if fallback_result is None:
                        raise
                    answer = fallback_result[0]
                    replanning_reason = "analysis_error"
                    replanning_source = "fallback"
                    break

            if not bool(answer.get("is_sql_translatable")) and replanning_reason is None:
                replanning_reason = (
                    "max_rounds_exhausted"
                    if self.max_rounds <= 0 or replanning_rounds >= self.max_rounds
                    else "analysis_still_not_translatable"
                )
                replanning_source = "rewrite_retrieval"
                final_payload = self._replan_payload(
                    source=replanning_source,
                    round_no=max(0, replanning_rounds),
                    descriptions=None,
                    returned_tables=[],
                    new_names=[],
                    total_tables=tables,
                    before_fingerprint=_schema_fingerprint(tables),
                    after_fingerprint=_schema_fingerprint(tables),
                    answer=answer,
                    summary=retrieval_summary,
                    termination_reason=replanning_reason,
                    neighbor_fallback_attempted=neighbor_fallback_attempted,
                    neighbor_fallback_used=neighbor_fallback_used,
                )
                self._record_replan_trace(context, final_payload)

            if not bool(answer.get("is_sql_translatable")) and fallback_result is None:
                fallback_result = await self._best_effort(
                    context, state, tables, answer,
                    reason=replanning_reason or "analysis_still_not_translatable",
                )
                if fallback_result is not None:
                    answer = fallback_result[0]

            translatable = bool(answer.get("is_sql_translatable"))
            sql = str(answer.get("sql_query") or "").strip()
            if translatable and not sql:
                raise ValueError("analysis marked SQL translatable without SQL")
            replanning = ReplanningState(
                current_round=replanning_rounds,
                max_rounds=self.max_rounds,
                explored_tables=tuple(supplementary_tables),
                reason=None if translatable else (
                    replanning_reason or "analysis_still_not_translatable"
                ),
            )
            candidate = None
            if translatable:
                database = state.database_context
                candidate = SqlCandidate(
                    sql=sql,
                    dialect=(database.dialect or database.database_type) if database else "unknown",
                    source="best_effort" if fallback_result else "generated",
                    signature=str(answer.get("signature") or answer.get("sql_signature") or "") or None,
                    confidence=_confidence(answer.get("confidence", 0.0)),
                    explanation=_text_field(answer.get("explanation")),
                    missing_information=_text_field(answer.get("missing_information")),
                    ambiguities=_text_field(answer.get("ambiguities")),
                    replanning=replanning,
                )
            analysis_snapshot = dict(_safe_analysis(answer))
            if candidate is not None:
                analysis_snapshot["sql_signature"] = (
                    candidate.signature or _sql_signature(candidate.sql)
                )
            next_state = state.evolve(
                analysis_result=analysis_snapshot,
                sql_candidate=candidate,
                replanning_rounds=replanning_rounds,
                supplementary_tables=tuple(supplementary_tables),
                retrieval_summary=retrieval_summary,
                business_terminal="none" if translatable else "followup",
            )
            await _emit_delivery(
                self.delivery_sink, context, "sql_query", self.name,
                {
                    "data": sql,
                    "conf": _confidence(answer.get("confidence", 0.0)),
                    "miss": answer.get("missing_information", ""),
                    "amb": answer.get("ambiguities", ""),
                    "exp": answer.get("explanation", ""),
                    "is_valid": translatable,
                    "replanning_rounds": replanning_rounds,
                    "supplementary_tables": list(supplementary_tables),
                    "source": "fallback" if fallback_result else "analysis",
                    "replanning_reason": replanning_reason,
                    "termination_reason": replanning_reason,
                    "analysis_translatable": translatable,
                    "untranslatable_reason": (
                        _safe_text(answer.get("untranslatable_reason"), 64)
                        if answer.get("untranslatable_reason") else None
                    ),
                    "analysis_contract_retry_used": bool(
                        answer.get("analysis_contract_retry_used")
                    ),
                    "semantic_retry_used": semantic_retry_used,
                    "diagnostic_probe_available": any(
                        item.get("diagnostic_probe_available") is True
                        for item in context.trace.metadata.get("analysis_fallbacks", [])
                        if isinstance(item, Mapping)
                    ),
                    "final_schema_table_names": _safe_table_names(tables),
                    "final_schema_column_refs": _column_refs(tables),
                },
            )
            if not translatable:
                followup = await self._followup(state, answer)
                next_state = next_state.evolve(terminal_message=followup)
                await _emit_delivery(
                    self.delivery_sink, context, "followup_questions", self.name,
                    {
                        "message": followup,
                        "missing_information": answer.get("missing_information", ""),
                        "ambiguities": answer.get("ambiguities", ""),
                    },
                    final_response=True,
                )
            return StageResult.success(
                next_state,
                stage=self.name,
                metadata={
                    "replanning_rounds": replanning_rounds,
                    "business_terminal": next_state.business_terminal,
                    "neighbor_fallback_used": neighbor_fallback_used,
                    "neighbor_fallback_attempted": neighbor_fallback_attempted,
                    "schema_fingerprint_count": len(schema_fingerprints),
                    "replanning_reason": replanning_reason,
                    "replanning_source": replanning_source,
                    "analysis_translatable": translatable,
                    "untranslatable_reason": (
                        _safe_text(answer.get("untranslatable_reason"), 64)
                        if answer.get("untranslatable_reason") else None
                    ),
                    "analysis_contract_retry_used": bool(
                        answer.get("analysis_contract_retry_used")
                    ),
                    "semantic_retry_used": semantic_retry_used,
                    "diagnostic_probe_available": any(
                        item.get("diagnostic_probe_available") is True
                        for item in context.trace.metadata.get("analysis_fallbacks", [])
                        if isinstance(item, Mapping)
                    ),
                    "last_replan": last_replan_payload,
                    "final_schema_table_names": _safe_table_names(tables),
                    "final_schema_column_refs": _column_refs(tables),
                },
            )
        except asyncio.CancelledError:  # pylint: disable=try-except-raise
            raise
        except asyncio.TimeoutError as exc:
            error = _error(
                "analysis_timeout", self.name,
                "SQL analysis timed out", retryable=True, cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.timed_out(stage=self.name, error=error)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            error = _error(
                "analysis_failed", self.name,
                "SQL analysis failed", cause=exc,
            )
            await _emit_delivery(
                self.delivery_sink, context, "error", self.name,
                _error_payload(error),
                final_response=True,
            )
            return StageResult.failed(error=error, stage=self.name)


__all__ = ["AnalysisAndReplanStage"]
