"""Safe deterministic JSON and human-readable evaluation reports."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import expressions as exp

from .models import ComparisonReport, EvaluationReport, _redact_json
from .trace_adapter import diagnose_trace, _safe_table_names, _safe_column_refs


def _atomic_write(destination: Path, payload: bytes) -> Path:
    """Atomically replace an explicitly selected destination."""

    if not str(destination).strip():
        raise ValueError("report output path is required")
    if destination.exists() and destination.is_dir():
        raise IsADirectoryError(str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{destination.name}.", suffix=".tmp",
            dir=destination.parent, delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return destination


def _markdown_cell(value, *, limit: int = 600) -> str:
    """Return a bounded Markdown-table cell from already-redacted data."""

    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    else:
        text = str(value)
    return text[:limit].replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def _pass_label(value) -> str:
    if value is None:
        return "—"
    return "通过" if value else "失败"


def _config_cell(value) -> str:
    if isinstance(value, bool):
        return "启用" if value else "禁用"
    return _markdown_cell(value)


def _percentage(value) -> str:
    try:
        return f"{float(value) * 100:.2f}%"
    except (TypeError, ValueError):
        return "—"


def _elapsed_seconds(result: dict) -> str:
    value = (result.get("metrics") or {}).get("runner_elapsed_ms")
    try:
        return f"{float(value) / 1000:.2f}"
    except (TypeError, ValueError):
        return "—"


def _milliseconds(value) -> str:
    """Render a bounded stage duration in milliseconds."""

    if value is None:
        return "—"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "—"


def _stage_latency_rows(stage_metrics: dict) -> list[tuple[str, dict]]:
    """Return deterministic stage metric rows from new or old reports."""

    if not isinstance(stage_metrics, dict):
        return []
    return sorted(
        (
            str(stage), metrics if isinstance(metrics, dict) else {}
        )
        for stage, metrics in stage_metrics.items()
    )


def _difficulty_breakdown(results: list[dict]) -> list[dict]:
    """Build deterministic difficulty-by-final-outcome contingency rows."""

    buckets: dict[str, dict[str, int]] = {}
    for result in results:
        difficulty = str(result.get("difficulty") or "unknown").lower()
        bucket = buckets.setdefault(
            difficulty, {"total": 0, "passed": 0, "not_passed": 0},
        )
        bucket["total"] += 1
        bucket["passed" if result.get("passed") else "not_passed"] += 1
    ordered = [
        difficulty for difficulty in ("easy", "medium", "hard", "unknown")
        if difficulty in buckets
    ]
    ordered.extend(sorted(set(buckets) - set(ordered)))
    total_cases = len(results)
    return [
        {
            "difficulty": difficulty,
            **buckets[difficulty],
            "case_share": buckets[difficulty]["total"] / total_cases if total_cases else 0.0,
        }
        for difficulty in ordered
    ]


def _count_percentage(count: int, total: int) -> str:
    """Render one contingency-table cell as count plus row percentage."""

    rate = count / total if total else 0.0
    return f"{count}（{_percentage(rate)}）"


_TRACE_CATEGORY_DESCRIPTIONS = {
    "retrieval technical failure": "向量/图/Provider/超时或补充检索技术故障",
    "retrieval quality/convergence failure": "召回不足、无新增表或重规划未收敛",
    "analysis or structured-output failure": "Analysis、结构化输出或格式校验失败",
    "deterministic probe": "历史 trace 中出现确定性探针（新方案仅记录可用性，不作为最终 SQL）",
    "semantic mismatch": "SQL 可执行但结果与 Gold 不等价",
    "execution failure": "SQL Runner 或数据库执行失败",
}
_TRACE_CATEGORY_ORDER = tuple(_TRACE_CATEGORY_DESCRIPTIONS)
_TRACE_REASON_ORDER = (
    "no_rewrite_descriptions", "supplementary_retrieval_error", "no_new_tables",
    "neighbor_no_new_tables", "schema_fingerprint_unchanged", "max_rounds_exhausted",
    "analysis_still_not_translatable", "no_schema_progress",
    "schema_fingerprint_repeated", "neighbor_no_schema_progress",
)
_TRACE_SOURCE_ORDER = {
    "initial_schema", "rewrite_retrieval", "neighbor", "fallback", "final_schema",
}
_SCHEMA_TRACE_STAGES = {
    "schema_retrieval", "schema_reexploration", "schema_replan", "retrieval_replan",
}
_RETURNED_NAME_KEYS = (
    "returned_table_names", "retrieved_table_names", "selected_table_names",
    "candidate_table_names",
)
_NEW_NAME_KEYS = ("new_table_names", "added_table_names", "new_tables")
_FINAL_NAME_KEYS = (
    "final_schema_table_names", "final_tables", "selected_tables", "table_names",
)
_COLUMN_KEYS = (
    "matched_column_refs", "protected_column_refs", "new_column_refs",
    "dropped_protected_column_refs", "returned_column_refs",
)


def _record_value(record: dict, key: str, default=None):
    if isinstance(record, dict):
        return record.get(key, default)
    return getattr(record, key, default)


def _record_output(record: dict) -> dict:
    output = _record_value(record, "output_summary", {})
    return output if isinstance(output, dict) else {}


def _base_stage(value) -> str:
    return re.sub(r"#\d+$", "", str(value or "")).strip()


def _safe_report_reason(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    # Reason values are machine-generated enums.  Filtering here is required
    # for old JSON artifacts that predate the adapter allow-list.
    if not re.fullmatch(r"[a-z0-9_:.]{1,96}", text):
        return None
    return text


def _safe_report_source(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text in _TRACE_SOURCE_ORDER else None


def _names_from_output(output: dict, keys: tuple[str, ...]) -> tuple[list[str], bool]:
    for key in keys:
        if key not in output or output.get(key) is None:
            continue
        names, truncated = _safe_table_names(output.get(key))
        return names, truncated or bool(output.get(f"{key}_truncated"))
    return [], False


def _columns_from_output(output: dict, keys: tuple[str, ...]) -> tuple[list[str], bool]:
    for key in keys:
        if key not in output or output.get(key) is None:
            continue
        refs, truncated = _safe_column_refs(output.get(key))
        return refs, truncated or bool(output.get(f"{key}_truncated"))
    return [], False


def _analysis_trace_summary(result: dict) -> dict[str, Any]:
    """Collect the latest safe Analysis/recovery fields for one case."""

    summary = {
        "untranslatable_reason": None,
        "analysis_contract_retry_used": False,
        "semantic_retry_used": False,
        "diagnostic_probe_available": False,
        "best_effort_status": None,
        "best_effort_attempts": 0,
        "best_effort_failure_code": None,
        "progress_types": [],
    }
    for record in result.get("trace") or []:
        output = _record_output(record)
        if output.get("untranslatable_reason"):
            summary["untranslatable_reason"] = _safe_report_reason(
                output.get("untranslatable_reason")
            )
        for key in ("analysis_contract_retry_used", "semantic_retry_used", "diagnostic_probe_available"):
            if output.get(key) is True:
                summary[key] = True
        for key in ("best_effort_status", "best_effort_failure_code"):
            if output.get(key) is not None:
                summary[key] = str(output.get(key))[:128]
        if output.get("best_effort_status") is not None and (
            output.get("best_effort_attempts") is not None
            or output.get("attempts") is not None
        ):
            try:
                summary["best_effort_attempts"] = max(
                    summary["best_effort_attempts"],
                    min(int(
                        output.get("best_effort_attempts", output.get("attempts"))
                        or 0
                    ), 10_000),
                )
            except (TypeError, ValueError):
                pass
        progress = output.get("schema_progress_type")
        if progress and progress not in summary["progress_types"]:
            summary["progress_types"].append(str(progress)[:64])
    return summary


def _schema_trace_rows(result: dict) -> list[dict]:
    """Return safe per-round schema table sets from old or new trace JSON."""

    rows: list[dict] = []
    for index, record in enumerate(result.get("trace") or [], start=1):
        output = _record_output(record)
        stage = _base_stage(_record_value(record, "stage", ""))
        returned, returned_truncated = _names_from_output(output, _RETURNED_NAME_KEYS)
        new, new_truncated = _names_from_output(output, _NEW_NAME_KEYS)
        final, final_truncated = _names_from_output(output, _FINAL_NAME_KEYS)
        matched_columns, matched_columns_truncated = _columns_from_output(
            output, ("matched_column_refs", "returned_column_refs", "candidate_column_refs"),
        )
        protected_columns, protected_columns_truncated = _columns_from_output(
            output, ("protected_column_refs",),
        )
        new_columns, new_columns_truncated = _columns_from_output(
            output, ("new_column_refs",),
        )
        dropped_columns, dropped_columns_truncated = _columns_from_output(
            output, ("dropped_protected_column_refs",),
        )
        pruned, pruned_truncated = _names_from_output(
            output, ("pruning_accepted_table_names",)
        )
        reason = None
        for key in (
            "reason", "stop_reason", "replan_reason", "replanning_reason",
            "termination_reason", "failure_reason",
        ):
            reason = _safe_report_reason(output.get(key))
            if reason:
                break
        source = None
        for key in (
            "source", "retrieval_source", "fallback_source", "stage_source",
            "route", "retrieval_route",
        ):
            source = _safe_report_source(output.get(key))
            if source:
                break
        explicit_source = source is not None
        # A termination reason carried by ``sql_query`` is useful in the
        # diagnosis summary, but it is not itself a schema-round snapshot.
        # Only schema stages or actual table-name sets become rows here.
        has_schema_signal = bool(stage in _SCHEMA_TRACE_STAGES or returned or new or final)
        if not has_schema_signal:
            continue
        if source is None:
            # These inferences are explicitly labelled by the `inferred` flag
            # below; they make legacy traces useful without pretending that an
            # old event carried a source field it did not actually carry.
            if stage == "schema_retrieval" and str(output.get("method") or "").lower() in {
                "database_metadata", "fallback", "metadata_fallback",
            }:
                source = "fallback"
            elif stage == "schema_retrieval":
                source = "initial_schema"
            elif stage in {"schema_reexploration", "schema_replan", "retrieval_replan"}:
                source = "rewrite_retrieval"
            elif stage == "schema_fallback":
                source = "fallback"
        inferred = not explicit_source
        round_value = output.get("round", output.get("replanning_round"))
        try:
            round_number = int(round_value) if round_value is not None else None
        except (TypeError, ValueError):
            round_number = None
        if round_number is None and stage in {"schema_reexploration", "schema_replan", "retrieval_replan"}:
            round_number = 1
        rows.append({
            "trace_index": index,
            "stage": stage or "schema_retrieval",
            "round": round_number,
            "source": source,
            "source_display": f"{source}（推断）" if source and inferred else source,
            "reason": reason,
            "returned": returned,
            "new": new,
            "final": final,
            "pruned": pruned,
            "matched_columns": matched_columns,
            "protected_columns": protected_columns,
            "new_columns": new_columns,
            "dropped_columns": dropped_columns,
            "progress_type": _safe_report_reason(output.get("schema_progress_type")),
            "truncated": (
                returned_truncated or new_truncated or final_truncated
                or pruned_truncated or matched_columns_truncated
                or protected_columns_truncated or new_columns_truncated
                or dropped_columns_truncated
            ),
        })
    return rows


def _trace_diagnosis(result: dict) -> dict:
    return diagnose_trace(
        result.get("trace") or [],
        issue_tags=result.get("issue_tags") or [],
    )


def _pipeline_outcome(result: dict) -> str:
    status = str(result.get("status") or "failed")
    has_sql = bool(result.get("final_sql") or result.get("agent_sql"))
    sql_text = "已生成 SQL" if has_sql else "未生成 SQL"
    if status == "passed" or result.get("passed") is True:
        return f"通过（{sql_text}）"
    if status == "error":
        return f"Error（{sql_text}）"
    return f"失败（{sql_text}）"


def _trace_category_counts(results: list[dict]) -> dict[str, int]:
    counts = {category: 0 for category in _TRACE_CATEGORY_ORDER}
    for result in results:
        for category in _trace_diagnosis(result).get("categories") or []:
            if category in counts:
                counts[category] += 1
    return counts


def _trace_reason_counts(results: list[dict]) -> dict[str, int]:
    counts = {reason: 0 for reason in _TRACE_REASON_ORDER}
    for result in results:
        seen: set[str] = set()
        for record in result.get("trace") or []:
            output = _record_output(record)
            for key in (
                "reason", "stop_reason", "replan_reason", "replanning_reason",
                "termination_reason", "failure_reason",
            ):
                reason = _safe_report_reason(output.get(key))
                if reason in counts and reason not in seen:
                    counts[reason] += 1
                    seen.add(reason)
                    break
    return counts


def _analysis_reason_counts(results: list[dict]) -> dict[str, int]:
    reasons = {
        "schema_gap": 0, "business_ambiguity": 0,
        "unsupported": 0, "model_uncertain": 0,
    }
    for result in results:
        reason = _analysis_trace_summary(result).get("untranslatable_reason")
        if reason in reasons:
            reasons[reason] += 1
    return reasons


def _schema_progress_counts(results: list[dict]) -> dict[str, int]:
    counts = {
        "new_tables_only": 0, "new_columns_only": 0,
        "new_tables_and_columns": 0, "no_schema_progress": 0,
        "schema_fingerprint_repeated": 0,
    }
    for result in results:
        for row in _schema_trace_rows(result):
            progress = row.get("progress_type")
            if progress in counts:
                counts[progress] += 1
            elif row.get("reason") in counts:
                counts[row["reason"]] += 1
    return counts


def _column_budget_counts(results: list[dict]) -> dict[str, int]:
    """Aggregate observed column protection/eviction counts for the report."""

    counts = {"matched": 0, "protected": 0, "dropped": 0}
    for result in results:
        for row in _schema_trace_rows(result):
            counts["matched"] += len(row.get("matched_columns") or ())
            counts["protected"] += len(row.get("protected_columns") or ())
            counts["dropped"] += len(row.get("dropped_columns") or ())
    return counts


def _diagnostic_probe_count(results: list[dict]) -> int:
    return sum(
        1 for result in results
        if _analysis_trace_summary(result).get("diagnostic_probe_available")
    )


def _final_deterministic_probe_count(results: list[dict]) -> int:
    """Count legacy probe-as-answer records, excluding advisory availability.

    New fallback traces deliberately set ``deterministic_probe`` to false and
    only expose ``diagnostic_probe_available``.  Historical artifacts may
    still contain the old marker/method, so keep this counter compatible with
    both shapes.  The metric is an acceptance guard: it must remain zero for
    new runs.
    """

    count = 0
    for result in results:
        for record in result.get("trace") or []:
            output = _record_output(record)
            if output.get("deterministic_probe") is True:
                count += 1
                break
            if str(output.get("method") or "").strip().lower() == "deterministic_probe":
                count += 1
                break
    return count


def _code_block(value, language: str = "sql") -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    # Four-backtick fences safely contain ordinary SQL/Markdown triple fences.
    return [f"````{language}", text.replace("````", "```"), "````"]


def _error_diagnostics(result: dict) -> list[dict]:
    """Extract only the explicit safe diagnostic allow-list from trace rows."""

    diagnostics = []
    seen = set()
    for record in result.get("trace") or []:
        error_code = record.get("error_code")
        output = record.get("output_summary") or {}
        if not error_code and not output.get("cause_type") and not any(
            output.get(key) for key in (
                "initial_error_code", "healer_error_code", "execution_error_code",
            )
        ):
            continue
        item = {
            "error_code": error_code,
            "initial_error_code": output.get("initial_error_code"),
            "healer_error_code": output.get("healer_error_code"),
            "execution_error_code": output.get("execution_error_code"),
            "cause_type": output.get("cause_type"),
            "provider_code": output.get("provider_code"),
            "status_code": output.get("status_code"),
            "retryable": output.get("retryable"),
            "attempts": output.get("attempts"),
            "reason_detail": output.get("reason_detail"),
        }
        key = tuple(item.values())
        if key not in seen:
            seen.add(key)
            diagnostics.append(item)
    return [
        item for item in diagnostics
        if item.get("cause_type") or item.get("provider_code") or not any(
            other.get("error_code") == item.get("error_code")
            and (other.get("cause_type") or other.get("provider_code"))
            for other in diagnostics
        )
    ]


# ---------------------------------------------------------------------------
# Gold SQL -> final Trace Schema coverage
# ---------------------------------------------------------------------------
# The evaluator deliberately keeps this logic in the report layer.  It is a
# diagnostic metric, not a second SQL evaluator, and therefore must be
# conservative: when sqlglot cannot prove a column's physical owner we mark
# the case incomplete instead of guessing and reporting a false positive.
_SCHEMA_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_$-]{1,96}$", re.UNICODE)
_SCHEMA_LIST_LIMIT = 128


def _schema_identifier(value: Any) -> str | None:
    """Return one safe SQL identifier without retaining SQL/prompt text."""

    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) > 128 or not text:
        return None
    # sqlglot normally returns unquoted ``name`` values, but the helper is
    # also used for identifiers read from a legacy trace.
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'`', '"'}:
        text = text[1:-1].strip()
    if not _SCHEMA_IDENTIFIER_RE.fullmatch(text):
        return None
    return text


def _schema_table_name(value: Any) -> str | None:
    """Canonicalize a table name for case-insensitive MySQL comparison."""

    if not isinstance(value, str):
        return None
    parts = [part.strip() for part in value.split(".") if part.strip()]
    if not parts:
        return None
    # A final component is the physical table name.  This makes a trace that
    # emits ``db.orders`` comparable to Gold SQL's ``orders`` while retaining
    # no unbounded/free-form identifier.
    return _schema_identifier(parts[-1])


def _schema_column_ref(table: Any, column: Any) -> str | None:
    table_name = _schema_table_name(table)
    column_name = _schema_identifier(column)
    if not table_name or not column_name:
        return None
    return f"{table_name}.{column_name}"


def _schema_dedupe(values: list[str]) -> list[str]:
    """Deduplicate safe identifiers while preserving SQL traversal order."""

    result: list[str] = []
    seen: set[str] = set()
    for value in values[:_SCHEMA_LIST_LIMIT]:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _schema_ancestor(node: Any, expression_type: Any) -> Any | None:
    """Find the nearest sqlglot ancestor, tolerating old expression APIs."""

    current = getattr(node, "parent", None)
    while current is not None:
        if isinstance(current, expression_type):
            return current
        current = getattr(current, "parent", None)
    return None


def _schema_source_nodes(select: Any) -> list[Any]:
    """Return only direct FROM/JOIN sources for one SELECT scope."""

    nodes: list[Any] = []
    from_clause = select.args.get("from_") or select.args.get("from")
    if from_clause is not None:
        first = getattr(from_clause, "this", None)
        if first is not None:
            nodes.append(first)
        for item in getattr(from_clause, "expressions", None) or []:
            nodes.append(item)
    for join in select.args.get("joins") or []:
        source = getattr(join, "this", None)
        if source is not None:
            nodes.append(source)
    # Some dialect constructs wrap a source in a parenthesis.  Unwrap only
    # the harmless expression wrapper; do not recurse into subqueries here.
    normalized: list[Any] = []
    seen: set[int] = set()
    for node in nodes:
        while isinstance(node, exp.Paren):
            inner = getattr(node, "this", None)
            if inner is None:
                break
            node = inner
        if id(node) not in seen:
            seen.add(id(node))
            normalized.append(node)
    return normalized


def _schema_select_sources(select: Any, cte_names: set[str]) -> tuple[list[dict], dict[str, list[dict]]]:
    """Describe direct physical/CTE/derived sources and alias resolution."""

    sources: list[dict] = []
    aliases: dict[str, list[dict]] = {}
    for node in _schema_source_nodes(select):
        descriptor: dict[str, Any]
        if isinstance(node, exp.Table):
            table_name = _schema_table_name(getattr(node, "name", None))
            if not table_name:
                continue
            alias_name = _schema_identifier(getattr(node, "alias_or_name", None))
            is_cte = table_name.casefold() in cte_names
            descriptor = {
                "kind": "cte" if is_cte else "physical",
                "table": table_name if not is_cte else None,
                "name": table_name,
            }
            keys = [table_name]
            if alias_name:
                keys.append(alias_name)
        elif isinstance(node, exp.Subquery):
            alias_name = _schema_identifier(getattr(node, "alias_or_name", None))
            descriptor = {"kind": "derived", "table": None, "name": alias_name}
            keys = [alias_name] if alias_name else []
        else:
            # UNNEST/table functions/lateral sources do not prove a physical
            # table for unqualified columns, so keep them as a non-physical
            # source and force conservative attribution.
            alias_name = _schema_identifier(getattr(node, "alias_or_name", None))
            descriptor = {"kind": "derived", "table": None, "name": alias_name}
            keys = [alias_name] if alias_name else []
        sources.append(descriptor)
        for key in keys:
            folded = key.casefold()
            bucket = aliases.setdefault(folded, [])
            if descriptor not in bucket:
                bucket.append(descriptor)
    return sources, aliases


def _schema_safe_unknown(value: Any) -> str | None:
    """Return a bounded diagnostic column marker, never arbitrary SQL text."""

    if not isinstance(value, str):
        return None
    parts = [part for part in value.split(".") if part]
    if len(parts) == 2:
        return _schema_column_ref(parts[0], parts[1])
    return _schema_identifier(value)


def _gold_schema_requirements(gold_sql: Any, dialect: str = "mysql") -> dict[str, Any]:
    """Parse Gold SQL into conservative physical table/column requirements.

    ``required_columns`` contains canonical ``table.column`` refs only when
    sqlglot and the current SELECT scope make ownership unambiguous.  CTE and
    derived-table names are never reported as physical tables.  The returned
    ``unknown_columns`` flag makes any unresolved attribution visible to the
    report and prevents strict coverage from becoming a false positive.
    """

    base = {
        "status": "no_gold_sql",
        "required_tables": [],
        "required_columns": [],
        "unknown_columns": [],
        "columns_known": False,
        "parse_error": None,
    }
    if not isinstance(gold_sql, str) or not gold_sql.strip():
        return base
    # Do not let a malformed or unexpectedly huge fixture turn report
    # rendering into an unbounded parser operation.
    if len(gold_sql) > 200_000:
        base["status"] = "parse_error"
        base["parse_error"] = "gold_sql_too_large"
        return base
    read_dialect = str(dialect or "mysql").strip().lower() or "mysql"
    try:
        statements = sqlglot.parse(gold_sql, read=read_dialect)
        if len(statements) != 1 or statements[0] is None:
            raise ValueError("expected exactly one SQL statement")
        tree = statements[0]
    except Exception:  # sqlglot exposes dialect-specific parser exceptions
        base["status"] = "parse_error"
        base["parse_error"] = "gold_sql_parse_error"
        return base

    table_names: list[str] = []
    cte_names: set[str] = set()
    try:
        for cte in tree.find_all(exp.CTE):
            alias = _schema_identifier(getattr(cte, "alias_or_name", None))
            if alias:
                cte_names.add(alias.casefold())
        for table in tree.find_all(exp.Table):
            table_name = _schema_table_name(getattr(table, "name", None))
            if table_name and table_name.casefold() not in cte_names:
                table_names.append(table_name)
    except Exception:
        # A valid parse with an unusual extension node still yields a safe
        # incomplete result rather than making the whole Markdown report fail.
        base["status"] = "parse_error"
        base["parse_error"] = "gold_sql_schema_walk_error"
        return base

    column_refs: list[str] = []
    unknown_columns: list[str] = []
    try:
        select_nodes = list(tree.find_all(exp.Select))
        if isinstance(tree, exp.Select) and not any(item is tree for item in select_nodes):
            select_nodes.insert(0, tree)
    except Exception:
        base["status"] = "parse_error"
        base["parse_error"] = "gold_sql_select_walk_error"
        return base
    if not select_nodes:
        # Text2SQL Gold is expected to be a query.  Treat a valid but
        # non-SELECT command as non-attributable rather than claiming a
        # vacuous full Schema match.
        base["status"] = "parse_error"
        base["parse_error"] = "gold_sql_no_query_select"
        return base
    for select in select_nodes:
        sources, aliases = _schema_select_sources(select, cte_names)
        physical_sources = [source for source in sources if source["kind"] == "physical"]
        # Projection aliases can be used by ORDER BY/GROUP BY.  Such an
        # unqualified reference is not a base-table column and should not be
        # guessed as one in a multi-table scope.
        projection_aliases = {
            alias.casefold()
            for item in getattr(select, "expressions", None) or []
            if isinstance(item, exp.Alias)
            for alias in [_schema_identifier(getattr(item, "alias", None))]
            if alias
        }
        for column in select.find_all(exp.Column):
            if _schema_ancestor(column, exp.Select) is not select:
                continue
            column_name = _schema_identifier(getattr(column, "name", None))
            if not column_name or column_name == "*":
                continue
            qualifier = _schema_identifier(getattr(column, "table", None))
            if qualifier:
                matches = aliases.get(qualifier.casefold(), [])
                physical = [source for source in matches if source["kind"] == "physical"]
                if len(physical) == 1 and physical[0].get("table"):
                    ref = _schema_column_ref(physical[0]["table"], column_name)
                    if ref:
                        column_refs.append(ref)
                else:
                    # A qualifier that names a CTE/derived table is not a
                    # physical owner.  Its underlying SELECT is walked
                    # independently below, so do not falsely classify an
                    # otherwise resolvable projected column as unknown here.
                    # If this scope also has physical sources, however, the
                    # ownership is genuinely ambiguous and remains visible.
                    if physical_sources:
                        marker = _schema_safe_unknown(f"{qualifier}.{column_name}")
                        if marker:
                            unknown_columns.append(marker)
                continue
            # A column in ORDER/GROUP/HAVING may refer to an output alias.
            # Skip that expression only when the alias is explicitly present;
            # every other unqualified name requires exactly one physical source
            # table in the current scope.
            clause = _schema_ancestor(column, (exp.Order, exp.Group, exp.Having))
            if clause is not None and column_name.casefold() in projection_aliases:
                continue
            if len(sources) == 1 and len(physical_sources) == 1:
                ref = _schema_column_ref(physical_sources[0].get("table"), column_name)
                if ref:
                    column_refs.append(ref)
            elif physical_sources:
                marker = _schema_safe_unknown(column_name)
                if marker:
                    unknown_columns.append(marker)

    base.update({
        "status": "parsed",
        "required_tables": _schema_dedupe(table_names),
        "required_columns": _schema_dedupe(column_refs),
        "unknown_columns": _schema_dedupe(unknown_columns),
        "columns_known": not bool(unknown_columns),
    })
    return base


def _trace_schema_field(
    records: list[Any], field: str, *, converter: Any,
) -> tuple[list[str], bool, str | None, bool]:
    """Read one final-schema field with analysis-first fallback semantics."""

    analysis_records = [
        record for record in records
        if _base_stage(_record_value(record, "stage", "")) == "analysis"
    ]
    schema_stage_names = set(_SCHEMA_TRACE_STAGES) | {"schema_fallback"}
    schema_records = [
        record for record in records
        if _base_stage(_record_value(record, "stage", "")) in schema_stage_names
    ]
    # First use the latest Analysis field, independently for tables/columns.
    # This matters for traces where the final analysis writes tables but the
    # last schema event is the only event that wrote final columns.
    candidates = [(record, "analysis") for record in reversed(analysis_records)]
    candidates.extend(
        (record, _base_stage(_record_value(record, "stage", "")))
        for record in reversed(schema_records)
    )
    for record, source in candidates:
        output = _record_output(record)
        if field not in output or output.get(field) is None:
            continue
        raw = output.get(field)
        values, truncated = converter(raw)
        # A non-empty value that was entirely rejected by the safety adapter is
        # not reliable evidence.  Keep searching fallback events; if none is
        # valid, expose ``available=False`` below.
        if raw and not values:
            continue
        return values, True, source, truncated
    return [], False, None, False


def _trace_schema_snapshot(result: dict) -> dict[str, Any]:
    """Select final table/column evidence from one result's safe trace."""

    records = result.get("trace") or []
    if not isinstance(records, list):
        records = list(records) if isinstance(records, (tuple, set)) else []
    tables, tables_available, table_source, table_truncated = _trace_schema_field(
        records, "final_schema_table_names", converter=_safe_table_names,
    )
    columns, columns_available, column_source, column_truncated = _trace_schema_field(
        records, "final_schema_column_refs", converter=_safe_column_refs,
    )
    # Normalize for matching while retaining the bounded, adapter-approved
    # values for report rendering.
    normalized_tables = _schema_dedupe(
        [name for name in (_schema_table_name(item) for item in tables) if name]
    )
    normalized_columns = _schema_dedupe(
        [
            ref for item in columns
            for ref in [
                _schema_column_ref(*item.split(".", 1))
                if isinstance(item, str) and item.count(".") == 1 else None
            ]
            if ref
        ]
    )
    return {
        "table_names": normalized_tables,
        "column_refs": normalized_columns,
        "tables_available": tables_available,
        "columns_available": columns_available,
        "table_source": table_source,
        "column_source": column_source,
        "table_truncated": table_truncated,
        "column_truncated": column_truncated,
    }


def _dataset_case_values(dataset: Any) -> dict[str, Any]:
    """Return a bounded id -> case map for EvaluationDataset-like inputs."""

    if dataset is None:
        return {}
    if isinstance(dataset, Mapping):
        cases = dataset.get("cases") or []
    else:
        cases = getattr(dataset, "cases", dataset)
    if isinstance(cases, (str, bytes, Mapping)):
        return {}
    try:
        iterator = iter(cases)
    except TypeError:
        return {}
    result: dict[str, Any] = {}
    for case in iterator:
        case_id = case.get("id") if isinstance(case, Mapping) else getattr(case, "id", None)
        if case_id is None:
            continue
        key = str(case_id)
        if key and key not in result:
            result[key] = case
    return result


def _dataset_case_value(case: Any, key: str, default: Any = None) -> Any:
    if isinstance(case, Mapping):
        return case.get(key, default)
    return getattr(case, key, default)


def _sql_passed_for_schema_matrix(result: dict) -> bool:
    value = result.get("text2sql_passed")
    if value is not None:
        return bool(value)
    return bool(result.get("passed"))


def _schema_rate_cell(count: int, total: int) -> str:
    return f"{count}/{total}（{_percentage(count / total if total else 0.0)}）"


def _schema_list_text(values: Any, *, limit: int = 32) -> str:
    """Render safe identifiers in a bounded Markdown cell."""

    if not isinstance(values, (list, tuple)):
        return "—"
    items = [str(item) for item in list(values)[:limit] if str(item).strip()]
    text = "、".join(items) if items else "—"
    if len(values) > limit:
        text += " …（已截断）"
    return _markdown_cell(text, limit=800)


def _schema_coverage_summary(results: list[dict], dataset: Any | None) -> dict[str, Any]:
    """Calculate conservative Gold-vs-final-Trace Schema coverage metrics."""

    total = len(results)
    unavailable = {
        "available": False,
        "total": total,
        "cases": [],
        "table_complete_count": 0,
        "column_complete_count": 0,
        "strict_complete_count": 0,
        "table_complete_rate": 0.0,
        "column_complete_rate": 0.0,
        "strict_complete_rate": 0.0,
        "necessary_table_complete_rate": 0.0,
        "necessary_column_complete_rate": 0.0,
        "strict_schema_coverage_rate": 0.0,
        "gold_parse_failed_count": 0,
        "gold_columns_unknown_count": 0,
        "gold_unavailable_count": total,
        "dataset_case_missing_count": total,
        "final_schema_unavailable_count": total,
        "matrix": {
            "passed": {"complete": 0, "incomplete": 0, "total": 0},
            "failed": {"complete": 0, "incomplete": 0, "total": 0},
            "column_total": {"complete": 0, "incomplete": 0},
        },
    }
    if dataset is None:
        return unavailable

    case_map = _dataset_case_values(dataset)
    rows: list[dict[str, Any]] = []
    table_complete_count = 0
    column_complete_count = 0
    strict_complete_count = 0
    parse_failed = 0
    columns_unknown = 0
    gold_unavailable = 0
    dataset_case_missing = 0
    trace_unavailable = 0
    matrix = {
        "passed": {"complete": 0, "incomplete": 0, "total": 0},
        "failed": {"complete": 0, "incomplete": 0, "total": 0},
        "column_total": {"complete": 0, "incomplete": 0},
    }
    for result in results:
        case_id = str(result.get("test_case_id") or "")
        case = case_map.get(case_id)
        if case is None:
            dataset_case_missing += 1
            gold = _gold_schema_requirements(None)
            gold["status"] = "dataset_case_missing"
        else:
            gold = _gold_schema_requirements(
                _dataset_case_value(case, "ground_truth_sql"),
                _dataset_case_value(case, "dialect", "mysql"),
            )
        if gold["status"] == "parse_error":
            parse_failed += 1
        if gold["status"] == "no_gold_sql":
            gold_unavailable += 1
        if gold["status"] == "parsed" and not gold["columns_known"]:
            columns_unknown += 1
        snapshot = _trace_schema_snapshot(result)
        trace_is_unavailable = not snapshot["tables_available"] and not snapshot["columns_available"]
        if trace_is_unavailable:
            trace_unavailable += 1
        required_tables = list(gold.get("required_tables") or [])
        required_columns = list(gold.get("required_columns") or [])
        trace_tables = {item.casefold() for item in snapshot["table_names"]}
        trace_columns = {item.casefold() for item in snapshot["column_refs"]}
        missing_tables = [item for item in required_tables if item.casefold() not in trace_tables]
        missing_columns = [item for item in required_columns if item.casefold() not in trace_columns]
        parsed = gold["status"] == "parsed"
        table_complete = bool(
            parsed and not missing_tables
            and (snapshot["tables_available"] or not required_tables)
        )
        column_complete = bool(
            parsed and gold["columns_known"] and not missing_columns
            and (snapshot["columns_available"] or not required_columns)
        )
        strict_complete = table_complete and column_complete
        if table_complete:
            table_complete_count += 1
        if column_complete:
            column_complete_count += 1
        if strict_complete:
            strict_complete_count += 1
        if strict_complete:
            coverage_status = "complete"
        elif gold["status"] in {"parse_error", "no_gold_sql", "dataset_case_missing"}:
            coverage_status = "unknown"
        else:
            coverage_status = "incomplete"
        coverage_reason = gold["status"]
        if gold.get("unknown_columns"):
            coverage_reason = "unknown_column_attribution"
        elif missing_tables:
            coverage_reason = "missing_tables"
        elif missing_columns:
            coverage_reason = "missing_columns"
        matrix_row = "passed" if _sql_passed_for_schema_matrix(result) else "failed"
        matrix_column = "complete" if strict_complete else "incomplete"
        matrix[matrix_row][matrix_column] += 1
        matrix[matrix_row]["total"] += 1
        matrix["column_total"][matrix_column] += 1
        rows.append({
            "case_id": case_id,
            "required_tables": required_tables,
            "missing_tables": missing_tables,
            "required_columns": required_columns,
            "missing_columns": missing_columns,
            "unknown_columns": list(gold.get("unknown_columns") or []),
            "final_trace_tables": snapshot["table_names"],
            "final_trace_columns": snapshot["column_refs"],
            "trace_tables_available": snapshot["tables_available"],
            "trace_columns_available": snapshot["columns_available"],
            "table_complete": table_complete,
            "column_complete": column_complete,
            "strict_complete": strict_complete,
            "coverage_status": coverage_status,
            "coverage_reason": coverage_reason,
            "gold_status": gold["status"],
            "gold_parse_error": gold.get("parse_error"),
        })
    return {
        "available": True,
        "total": total,
        "cases": rows,
        "table_complete_count": table_complete_count,
        "column_complete_count": column_complete_count,
        "strict_complete_count": strict_complete_count,
        "table_complete_rate": table_complete_count / total if total else 0.0,
        "column_complete_rate": column_complete_count / total if total else 0.0,
        "strict_complete_rate": strict_complete_count / total if total else 0.0,
        "necessary_table_complete_rate": table_complete_count / total if total else 0.0,
        "necessary_column_complete_rate": column_complete_count / total if total else 0.0,
        "strict_schema_coverage_rate": strict_complete_count / total if total else 0.0,
        "gold_parse_failed_count": parse_failed,
        "gold_columns_unknown_count": columns_unknown,
        "gold_unavailable_count": gold_unavailable,
        "dataset_case_missing_count": dataset_case_missing,
        "final_schema_unavailable_count": trace_unavailable,
        "matrix": matrix,
    }


# This renderer intentionally keeps the document outline in one function so
# section order remains obvious and deterministic.
# pylint: disable=too-many-locals,too-many-branches,too-many-statements
def render_markdown_report(
    report: EvaluationReport, *, source_json: str | Path | None = None,
    dataset: Any | None = None,
) -> str:
    """Render one redacted evaluation report as deterministic Markdown."""

    if not isinstance(report, EvaluationReport):
        raise TypeError("Markdown rendering currently supports EvaluationReport only")
    # Keep a private, unredacted projection for coverage calculation.  The
    # coverage walker only consumes the allow-listed table/column fields and
    # applies its own identifier bounds; using it avoids the generic report
    # redactor's 100-item list cap turning a large final schema into a false
    # missing-column result.  All rendered text still comes from ``payload``.
    raw_payload = report.model_dump(mode="json", exclude_none=True)
    raw_results = list(raw_payload.get("results") or [])
    payload = _redact_json(raw_payload)
    results = list(payload.get("results") or [])
    metadata = payload.get("metadata") or {}
    total_elapsed_ms = sum(
        float((item.get("metrics") or {}).get("runner_elapsed_ms") or 0.0)
        for item in results
    )
    text2sql_cases = int(payload.get("text2sql_cases") or 0)
    has_end_to_end = any("pipeline_end_to_end_passed" in item for item in results)
    evaluation_mode = payload.get("evaluation_mode", "end_to_end")
    e2e_rate = (
        None
        if evaluation_mode == "sql_only"
        else (
            payload.get("pipeline_end_to_end_success_rate")
            if has_end_to_end else payload.get("pass_rate")
        )
    )
    schema_coverage = _schema_coverage_summary(raw_results, dataset)

    lines = [
        "# Text2SQL 评测报告",
        "",
        f"> Runner：`{_markdown_cell(payload.get('runner_label', 'default'))}`  ",
        f"> 数据集：`{_markdown_cell(payload.get('dataset_name', 'unknown'))}`  ",
        f"> 评测模式：`{_markdown_cell(payload.get('evaluation_mode', 'end_to_end'))}`  ",
    ]
    if source_json:
        lines.append(f"> JSON 源文件：`{_markdown_cell(Path(source_json).name)}`  ")
    lines.extend([
        "",
        "## 总体结果",
        "",
        "| 指标 | 结果 |",
        "|---|---:|",
        f"| 总用例 | {payload.get('total_cases', len(results))} |",
        f"| 通过 | {payload.get('passed_cases', 0)} |",
        f"| 失败 | {payload.get('failed_cases', 0)} |",
        f"| Error | {payload.get('error_cases', 0)} |",
        f"| 原有 Pass Rate | {_percentage(payload.get('pass_rate'))} |",
        (
            f"| Text2SQL 执行准确率 | {_percentage(payload.get('text2sql_execution_accuracy'))} "
            f"（{payload.get('text2sql_passed_cases', 0)}/{text2sql_cases}） |"
            if text2sql_cases else "| Text2SQL 执行准确率 | 未记录 |"
        ),
        f"| Pipeline 端到端成功率 | "
        f"{'未测量（sql_only）' if evaluation_mode == 'sql_only' else _percentage(e2e_rate)} |",
        f"| 累计 Runner 耗时 | {total_elapsed_ms / 1000:.2f} 秒 |",
        (
            f"| 平均每题耗时 | {total_elapsed_ms / len(results) / 1000:.2f} 秒 |"
            if results else "| 平均每题耗时 | 0.00 秒 |"
        ),
        "",
        "指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；"
        "`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。",
        "阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，"
        "但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，"
        "不会根据耗时阈值猜测。",
        "",
        "## Gold Schema 召回覆盖",
        "",
    ])
    if not schema_coverage["available"]:
        lines.extend([
            "Schema 召回指标：不可用（未传入 dataset；请使用 `render --dataset` "
            "或从运行脚本传入完整 EvaluationDataset）。",
        ])
    else:
        total_schema_cases = schema_coverage["total"]
        lines.extend([
            "必要 Schema 的分母固定为报告中的全部用例；无法解析 Gold SQL、无法确定列归属 "
            "或 Trace 没有最终 Schema 证据的用例不会静默计为覆盖。",
            "",
            "| 指标 | 数量/比例 |",
            "|---|---:|",
            f"| Gold 可解析用例 | {total_schema_cases - schema_coverage['gold_parse_failed_count'] - schema_coverage['gold_unavailable_count'] - schema_coverage['dataset_case_missing_count']} |",
            f"| Gold SQL 解析失败 | {schema_coverage['gold_parse_failed_count']} |",
            f"| Gold 列归属未知 | {schema_coverage['gold_columns_unknown_count']} |",
            f"| Gold/用例缺失 | {schema_coverage['gold_unavailable_count'] + schema_coverage['dataset_case_missing_count']} |",
            f"| Final Trace Schema 不可用 | {schema_coverage['final_schema_unavailable_count']} |",
            f"| 必要表完整召回率 | {_schema_rate_cell(schema_coverage['table_complete_count'], total_schema_cases)} |",
            f"| 必要列完整召回率 | {_schema_rate_cell(schema_coverage['column_complete_count'], total_schema_cases)} |",
            f"| 严格表+列召回率（主指标） | {_schema_rate_cell(schema_coverage['strict_complete_count'], total_schema_cases)} |",
            "",
            "### SQL 通过/失败 × Schema 完整/不完整",
            "",
            "`不完整/未知`合并展示所有非严格覆盖用例；解析或归属不可靠的用例归入该列。",
            "",
            "| SQL 结果 \\ Schema | 完整 | 不完整/未知 | 合计 |",
            "|---|---:|---:|---:|",
            f"| 通过 | {schema_coverage['matrix']['passed']['complete']} | {schema_coverage['matrix']['passed']['incomplete']} | {schema_coverage['matrix']['passed']['total']} |",
            f"| 失败 | {schema_coverage['matrix']['failed']['complete']} | {schema_coverage['matrix']['failed']['incomplete']} | {schema_coverage['matrix']['failed']['total']} |",
            f"| 合计 | {schema_coverage['matrix']['column_total']['complete']} | {schema_coverage['matrix']['column_total']['incomplete']} | {total_schema_cases} |",
            "",
            "### 逐题 Gold Schema 召回",
            "",
            "| 用例 | Gold 所需表 | 缺失表 | Gold 所需列 | 缺失列 | 未知列归属 | Final Trace 表 | Final Trace 列 | 覆盖状态 |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for schema_case in schema_coverage["cases"]:
            missing_or_unknown = schema_case["missing_columns"]
            lines.append(
                f"| `{_markdown_cell(schema_case['case_id'])}` "
                f"| {_schema_list_text(schema_case['required_tables'])} "
                f"| {_schema_list_text(schema_case['missing_tables'])} "
                f"| {_schema_list_text(schema_case['required_columns'])} "
                f"| {_schema_list_text(missing_or_unknown)} "
                f"| {_schema_list_text(schema_case['unknown_columns'])} "
                f"| {_schema_list_text(schema_case['final_trace_tables'])} "
                f"| {_schema_list_text(schema_case['final_trace_columns'])} "
                f"| `{_markdown_cell(schema_case['coverage_status'])}` "
                f"（{_markdown_cell(schema_case['coverage_reason'])}） |"
            )
    lines.extend([
        "",
        "## 阶段延迟",
        "",
        "| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    stage_rows = _stage_latency_rows(payload.get("stage_metrics") or {})
    if stage_rows:
        for stage, metrics in stage_rows:
            coverage_count = metrics.get("coverage_count", 0)
            coverage_rate = metrics.get("coverage_rate", metrics.get("coverage", 0.0))
            lines.append(
                f"| `{_markdown_cell(stage)}` | {_markdown_cell(metrics.get('count', 0))} "
                f"| {_markdown_cell(coverage_count)} | {_percentage(coverage_rate)} "
                f"| {_milliseconds(metrics.get('p50_ms'))} "
                f"| {_milliseconds(metrics.get('p95_ms'))} "
                f"| {_milliseconds(metrics.get('max_ms'))} "
                f"| {_markdown_cell(metrics.get('timeout_count', 0))} "
                f"| {_markdown_cell(metrics.get('retry_count'))} |"
            )
    else:
        lines.append("| — | 0 | 0 | 0.00% | — | — | — | 0 | 0 |")

    lines.extend([
        "",
        "## 运行配置",
        "",
        "| 配置 | 值 |",
        "|---|---|",
    ])
    if metadata:
        for key in sorted(metadata):
            lines.append(f"| {_markdown_cell(key)} | {_config_cell(metadata[key])} |")
    else:
        lines.append("| — | 未记录 |")

    lines.extend([
        "",
        "## 问题分布",
        "",
        "| Issue Tag | 数量 |",
        "|---|---:|",
    ])
    issue_counts = payload.get("issue_tag_counts") or {}
    if issue_counts:
        for key in sorted(issue_counts):
            lines.append(f"| {_markdown_cell(key)} | {issue_counts[key]} |")
    else:
        lines.append("| — | 0 |")

    category_counts = _trace_category_counts(results)
    lines.extend([
        "",
        "## Trace 诊断分布",
        "",
        "以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。",
        "",
        "| 原因类别 | 用例数 | 占全部用例 | 说明 |",
        "|---|---:|---:|---|",
    ])
    for category in _TRACE_CATEGORY_ORDER:
        lines.append(
            f"| {_markdown_cell(category)} | {category_counts[category]} "
            f"| {_percentage(category_counts[category] / len(results) if results else 0.0)} "
            f"| {_markdown_cell(_TRACE_CATEGORY_DESCRIPTIONS[category])} |"
        )
    lines.extend([
        "",
        "### 细粒度 Schema/Replan 原因",
        "",
        "| Reason | 用例数 |",
        "|---|---:|",
    ])
    reason_counts = _trace_reason_counts(results)
    for reason in _TRACE_REASON_ORDER:
        lines.append(f"| `{_markdown_cell(reason)}` | {reason_counts[reason]} |")

    analysis_reasons = _analysis_reason_counts(results)
    lines.extend([
        "",
        "### Analysis 不可转换原因",
        "",
        "| 原因 | 用例数 | 占全部用例 |",
        "|---|---:|---:|",
    ])
    for reason, count in analysis_reasons.items():
        lines.append(
            f"| `{_markdown_cell(reason)}` | {count} "
            f"| {_percentage(count / len(results) if results else 0.0)} |"
        )
    progress_counts = _schema_progress_counts(results)
    lines.extend([
        "",
        "### Schema 重规划进展",
        "",
        "| 进展类型 | 观测次数 |",
        "|---|---:|",
    ])
    for progress, count in progress_counts.items():
        lines.append(f"| `{_markdown_cell(progress)}` | {count} |")
    column_budget_counts = _column_budget_counts(results)
    matched_columns = column_budget_counts["matched"]
    protected_columns = column_budget_counts["protected"]
    lines.extend([
        "",
        "### 列级 Schema 预算",
        "",
        "| 指标 | 数量/比例 |",
        "|---|---:|",
        f"| 检索命中列（观测累计） | {matched_columns} |",
        f"| 进入 Prompt 的保护列（观测累计） | {protected_columns} |",
        f"| 因硬预算丢弃的保护列（观测累计） | {column_budget_counts['dropped']} |",
        f"| 保护列进入 Prompt 比例 | {_percentage(protected_columns / matched_columns if matched_columns else 0.0)} |",
        "",
        "### 探针兜底验收",
        "",
        "| 指标 | 数量 |",
        "|---|---:|",
        f"| 诊断探针可用（不作为最终 SQL） | {_diagnostic_probe_count(results)} |",
        f"| 最终探针 SQL 数量（验收目标 0） | {_final_deterministic_probe_count(results)} |",
    ])

    lines.extend([
        "",
        "## 难度与通过情况",
        "",
        "通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。",
        "",
        "| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |",
        "|---|---:|---:|---:|---:|",
    ])
    difficulty_rows = _difficulty_breakdown(results)
    for row in difficulty_rows:
        lines.append(
            f"| {_markdown_cell(row['difficulty'])} | {row['total']} "
            f"| {_count_percentage(row['passed'], row['total'])} "
            f"| {_count_percentage(row['not_passed'], row['total'])} "
            f"| {_percentage(row['case_share'])} |"
        )
    total_passed = sum(int(row["passed"]) for row in difficulty_rows)
    total_not_passed = sum(int(row["not_passed"]) for row in difficulty_rows)
    lines.append(
        f"| **合计** | **{len(results)}** "
        f"| **{_count_percentage(total_passed, len(results))}** "
        f"| **{_count_percentage(total_not_passed, len(results))}** | **100.00%** |"
    )

    lines.extend([
        "",
        "## 逐题结果",
        "",
        "| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |",
        "|---|---|---|---|---|---|---|---:|---|",
    ])
    for result in results:
        issues = ", ".join(result.get("issue_tags") or []) or "—"
        diagnosis = _trace_diagnosis(result)
        text2sql = _pass_label(result.get("text2sql_passed")) if (
            "text2sql_passed" in result
        ) else "—"
        end_to_end = _pass_label(result.get("pipeline_end_to_end_passed")) if (
            "pipeline_end_to_end_passed" in result
        ) else _pass_label(result.get("passed"))
        lines.append(
            f"| `{_markdown_cell(result.get('test_case_id'))}` "
            f"| {_markdown_cell(result.get('difficulty') or 'unknown')} "
            f"| {_markdown_cell(result.get('status'))} "
            f"| {_markdown_cell(_pipeline_outcome(result))} "
            f"| {_markdown_cell(diagnosis.get('summary') or 'no trace diagnosis')} "
            f"| {text2sql} | {end_to_end} | {_elapsed_seconds(result)} "
            f"| {_markdown_cell(issues)} |"
        )

    lines.extend(["", "## 逐题 Trace 诊断", ""])
    for result in results:
        diagnosis = _trace_diagnosis(result)
        case_id = _markdown_cell(result.get("test_case_id"))
        lines.extend([
            f"### `{case_id}`",
            "",
            f"- Pipeline outcome：{_markdown_cell(_pipeline_outcome(result))}",
            f"- Trace diagnosis：{_markdown_cell(diagnosis.get('summary') or 'no trace diagnosis')}",
        ])
        analysis_summary = _analysis_trace_summary(result)
        lines.extend([
            f"- Analysis 不可转换原因：{_markdown_cell(analysis_summary.get('untranslatable_reason'))}",
            f"- Analysis 合同纠正：{_pass_label(analysis_summary.get('analysis_contract_retry_used'))}",
            f"- Analysis 语义重判：{_pass_label(analysis_summary.get('semantic_retry_used'))}",
            f"- Best-effort：{_markdown_cell(analysis_summary.get('best_effort_status'))}，"
            f"尝试次数：{analysis_summary.get('best_effort_attempts', 0)}，"
            f"失败码：{_markdown_cell(analysis_summary.get('best_effort_failure_code'))}",
            f"- 诊断探针可用（不执行/不作为最终 SQL）："
            f"{_pass_label(analysis_summary.get('diagnostic_probe_available'))}",
        ])
        schema_rows = _schema_trace_rows(result)
        if schema_rows:
            lines.extend([
                "",
                "| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |",
                "|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|",
            ])
            for row in schema_rows:
                def _names_text(names: list[str], truncated: bool = False) -> str:
                    text = ", ".join(names) if names else "—"
                    if truncated:
                        text += " …（已截断）"
                    return _markdown_cell(text)

                lines.append(
                    f"| {row['trace_index']} | `{_markdown_cell(row['stage'])}` "
                    f"| {_markdown_cell(row['round'])} "
                    f"| {_markdown_cell(row['source_display'])} "
                    f"| {_markdown_cell(row['reason'])} "
                    f"| {_markdown_cell(row['progress_type'])} "
                    f"| {_names_text(row['returned'], row['truncated'])} "
                    f"| {_names_text(row['new'], row['truncated'])} "
                    f"| {_names_text(row['matched_columns'], row['truncated'])} "
                    f"| {_names_text(row['protected_columns'], row['truncated'])} "
                    f"| {_names_text(row['new_columns'], row['truncated'])} "
                    f"| {_names_text(row['dropped_columns'], row['truncated'])} "
                    f"| {_names_text(row['pruned'], row['truncated'])} "
                    f"| {_names_text(row['final'], row['truncated'])} |"
                )
        else:
            lines.append("- Schema/Replan 表集合：未记录（旧 trace 可能只有阶段消息或数量）。")
        lines.append("")

    failures = [item for item in results if not item.get("passed")]
    lines.extend(["", "## 失败详情", ""])
    if not failures:
        lines.append("全部用例通过。")
    for result in failures:
        case_id = _markdown_cell(result.get("test_case_id"))
        issues = ", ".join(result.get("issue_tags") or []) or "未记录"
        lines.extend([
            f"### `{case_id}`",
            "",
            f"- 难度：{_markdown_cell(result.get('difficulty') or 'unknown')}",
            f"- 状态：{_markdown_cell(result.get('status'))}",
            f"- Pipeline outcome：{_markdown_cell(_pipeline_outcome(result))}",
            f"- Trace diagnosis：{_markdown_cell(_trace_diagnosis(result).get('summary') or 'no trace diagnosis')}",
            f"- 问题：{_markdown_cell(issues)}",
            f"- Runner 耗时：{_elapsed_seconds(result)} 秒",
        ])
        diagnostics = _error_diagnostics(result)
        if diagnostics:
            lines.extend([
                "- 安全错误诊断：",
                "",
                "  | error_code | initial_error_code | healer_error_code | "
                "execution_error_code | cause_type | provider_code | HTTP | "
                "retryable | attempts | reason_detail |",
                "  |---|---|---|---|---|---|---:|---|---:|---|",
            ])
            for item in diagnostics:
                formatted = {
                    key: (
                        ("是" if value else "否")
                        if key == "retryable" and value is not None
                        else _markdown_cell(value)
                    )
                    for key, value in item.items()
                }
                lines.append(
                    f"  | {formatted['error_code']} | {formatted['initial_error_code']} "
                    f"| {formatted['healer_error_code']} | {formatted['execution_error_code']} "
                    f"| {formatted['cause_type']} "
                    f"| {formatted['provider_code']} | {formatted['status_code']} "
                    f"| {formatted['retryable']} | {formatted['attempts']} "
                    f"| {formatted['reason_detail']} |"
                )
        agent_artifact = result.get("agent_artifact") or {}
        gold_artifact = result.get("ground_truth_artifact") or {}
        if agent_artifact or gold_artifact:
            lines.extend([
                "",
                "| 结果 | Agent | Gold |",
                "|---|---|---|",
                f"| 列 | {_markdown_cell(agent_artifact.get('columns'))} "
                f"| {_markdown_cell(gold_artifact.get('columns'))} |",
                f"| 行数 | {_markdown_cell(agent_artifact.get('row_count'))} "
                f"| {_markdown_cell(gold_artifact.get('row_count'))} |",
                f"| 执行错误 | {_markdown_cell(agent_artifact.get('error_code'))} "
                f"| {_markdown_cell(gold_artifact.get('error_code'))} |",
            ])
        agent_sql = result.get("final_sql") or result.get("agent_sql")
        if agent_sql:
            lines.extend(["", "Agent SQL：", "", *_code_block(agent_sql)])
        gold_sql = gold_artifact.get("sql")
        if gold_sql:
            lines.extend(["", "Gold SQL：", "", *_code_block(gold_sql)])
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
# pylint: enable=too-many-locals,too-many-branches,too-many-statements


def write_markdown_report(
    report: EvaluationReport,
    path: str | Path,
    *,
    source_json: str | Path | None = None,
    dataset: Any | None = None,
) -> Path:
    """Atomically write a UTF-8 human-readable Markdown report."""

    destination = Path(path)
    payload = render_markdown_report(
        report, source_json=source_json, dataset=dataset,
    ).encode("utf-8")
    return _atomic_write(destination, payload)


def write_report(report: EvaluationReport | ComparisonReport, path: str | Path) -> Path:
    """Atomically write a caller-selected JSON path.

    No default output path is provided.  The parent directory is created only
    for the explicit destination requested by the caller.
    """

    destination = Path(path)
    if isinstance(report, EvaluationReport):
        payload = report.json_bytes()
    else:
        payload = json.dumps(
            _redact_json(report.model_dump(mode="json", exclude_none=True)),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    return _atomic_write(destination, payload)


def read_report(path: str | Path, *, comparison: bool = False) -> EvaluationReport | ComparisonReport:
    """Read a previously emitted report with explicit type selection."""

    payload = Path(path).read_text(encoding="utf-8")
    report_type = ComparisonReport if comparison else EvaluationReport
    report = report_type.model_validate_json(payload)
    # Recompute derived fields for legacy reports that predate stage metrics.
    # This keeps ``render`` useful for existing JSON artifacts while preserving
    # all raw per-case traces and outcomes.
    return report.finalize() if isinstance(report, EvaluationReport) else report


__all__ = [
    "read_report",
    "render_markdown_report",
    "write_markdown_report",
    "write_report",
]
