"""Bounded adapter from the online Text2SQL event stream to eval records.

The production pipeline deliberately emits rich SSE payloads (including query
rows and, in a few stages, SQL text).  Offline evaluation only needs a stable
event/stage contract.  This adapter therefore keeps counts, flags and hashes;
it never copies the complete result payload into a trace record.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Mapping, Optional

from .models import (
    PipelineInvocation,
    PipelineInvocationRecord,
    _bounded_text,
    _effective_duration,
)


_TEXT_LIMIT = 512
_SQL_LIMIT = 10_000
_TERMINAL_ERROR_STATUSES = {
    "error", "failed", "timed_out", "timeout", "cancelled", "canceled", "rejected",
}
_safe_text = _bounded_text


# These are deliberately small, explicit contracts.  The online event stream
# may contain prompts, SQL, result rows, provider exceptions and connection
# information; none of those are copied by the evaluation adapter.  New
# schema/replan producers can add fields only through this allow-list.
_TRACE_REASON_KEYS = (
    "reason", "stop_reason", "replan_reason", "replanning_reason",
    "termination_reason", "failure_reason", "diagnostic_reason",
    "untranslatable_reason",
)
_TRACE_SOURCE_KEYS = (
    "source", "retrieval_source", "fallback_source", "stage_source",
    "route", "retrieval_route",
)
_TRACE_COUNT_KEYS = (
    "round", "replanning_round", "max_rounds", "attempts",
    "best_effort_attempts",
    "retry_count", "retries", "retry_attempts", "timeout_count",
    "timeouts", "table_count", "column_count", "candidate_count",
    "candidate_table_count", "retrieved_table_count", "selected_table_count",
    "selected_column_count", "seed_count", "neighbor_count",
    "new_table_count", "num_new_tables", "new_column_count",
    "description_count", "rewrite_count", "rewrite_query_count",
    # V2 soft-pruning diagnostics.  These remain numeric allow-listed fields
    # so legacy/raw event payloads cannot inject arbitrary report text.
    "pruning_requested_count", "pruning_accepted_count",
    "matched_column_count", "protected_column_count",
    "dropped_protected_column_count",
)
_TRACE_FLAG_KEYS = (
    "timed_out", "timeout", "neighbor_attempted", "neighbor_used",
    "neighbor_fallback_attempted", "neighbor_fallback_used",
    "schema_fingerprint_changed", "fingerprint_changed", "schema_changed",
    "deterministic_probe", "fallback_used", "replan_triggered", "truncated",
    "is_valid", "translatable", "analysis_translatable",
    "diagnostic_probe_available", "analysis_contract_retry_used",
    "semantic_retry_used", "prompt_budget_truncated",
)
_TRACE_STRING_KEYS = (
    "schema_progress_type", "best_effort_status", "best_effort_failure_code",
)
_TRACE_SIGNATURE_KEYS = (
    "schema_fingerprint", "previous_schema_fingerprint", "fingerprint",
)
_TABLE_NAME_KEYS = (
    "returned_table_names", "new_table_names", "final_schema_table_names",
    "candidate_table_names", "selected_table_names", "retrieved_table_names",
    "added_table_names", "seed_table_names", "neighbor_table_names",
    "table_names", "new_tables", "neighbor_tables", "retrieved_tables",
    "selected_tables", "final_tables", "tables",
    "pruning_accepted_table_names", "retained_original_table_names",
)
_TABLE_NAME_LIMIT = 24
_TABLE_NAME_ITEM_LIMIT = 96
_COLUMN_REF_KEYS = (
    "matched_column_refs", "protected_column_refs",
    "dropped_protected_column_refs", "new_column_refs",
    "returned_column_refs", "initial_schema_column_refs",
    "final_schema_column_refs", "candidate_column_refs",
)
_COLUMN_REF_LIMIT = 128
_COLUMN_REF_ITEM_LIMIT = 192
_REPLAN_REASONS = frozenset({
    "no_rewrite_descriptions", "supplementary_retrieval_error", "no_new_tables",
    "neighbor_no_new_tables", "schema_fingerprint_unchanged", "max_rounds_exhausted",
    "analysis_still_not_translatable", "no_schema_progress",
    "schema_fingerprint_repeated", "neighbor_no_schema_progress",
})
_RETRIEVAL_TECHNICAL_REASONS = frozenset({
    "provider_error", "empty_result", "timeout", "context_fanout_timeout",
    "retrieval_error", "schema_retrieval_error", "context_fanout_failed",
})
_TRACE_CATEGORIES = (
    "retrieval technical failure",
    "retrieval quality/convergence failure",
    "analysis or structured-output failure",
    "deterministic probe",
    "semantic mismatch",
    "execution failure",
)


def _safe_nonnegative_int(value: Any) -> Optional[int]:
    """Return a bounded integer counter, or ``None`` for non-counters."""

    parsed = _bounded_scalar(value)
    if isinstance(parsed, bool):
        return None
    try:
        number = float(parsed)
    except (TypeError, ValueError):
        return None
    if number < 0 or not number.is_integer():
        return None
    return min(int(number), 1_000_000)


def _safe_table_name(value: Any) -> Optional[str]:  # pylint: disable=too-many-boolean-expressions
    """Keep one table identifier without retaining arbitrary payload text."""

    if isinstance(value, Mapping):
        for key in ("table_name", "table", "name", "entity_name"):
            if key in value:
                value = value[key]
                break
        else:
            return None
    if not isinstance(value, str):
        return None
    text = _safe_text(value, _TABLE_NAME_ITEM_LIMIT).strip()
    # Identifier lists are diagnostic only.  Remove formatting/control text
    # and refuse multiline or very free-form values that could be prompts.
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    # Accept ordinary identifiers, including schema-qualified and quoted
    # names.  Reject SQL/prompt-like prose, URLs, assignments and other
    # payload-shaped values even when they are short enough to fit the bound.
    identifier_part = r"[\w$][\w$-]*"
    quoted_part = r"(?:`[^`\r\n]{1,96}`|\"[^\"\r\n]{1,96}\")"
    is_identifier = bool(re.fullmatch(
        rf"(?:{identifier_part})(?:\.(?:{identifier_part}))*", text,
        flags=re.UNICODE,
    ))
    is_quoted_identifier = bool(re.fullmatch(
        rf"(?:{quoted_part})(?:\.(?:{quoted_part}|{identifier_part}))*", text,
        flags=re.UNICODE,
    ))
    lowered = text.lower()
    if (
        "://" in text
        or "=" in text
        or any(char in text for char in ";()[]{}\r\n")
        or lowered.startswith(("select ", "show ", "list ", "get ", "describe ", "return ", "please "))
        or lowered in {"password", "api_key", "token", "secret", "authorization", "credential"}
        or not (is_identifier or is_quoted_identifier)
    ):
        return None
    if len(text) > _TABLE_NAME_ITEM_LIMIT:
        text = text[:_TABLE_NAME_ITEM_LIMIT]
    return text


def _safe_table_names(value: Any) -> tuple[list[str], bool]:
    """Extract bounded table names from a producer-compatible value.

    Mapping rows are reduced to their name field; descriptions, columns and
    arbitrary nested payloads are never copied.  The second return value
    reports truncation so a report can distinguish an empty list from a capped
    list.
    """

    if value is None:
        return [], False
    if isinstance(value, (Mapping, str)):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return [], False
    truncated = len(values) > _TABLE_NAME_LIMIT
    names: list[str] = []
    for item in values[:_TABLE_NAME_LIMIT]:
        name = _safe_table_name(item)
        if name and name not in names:
            names.append(name)
    return names, truncated


def _safe_column_ref(value: Any) -> Optional[str]:
    """Keep exactly one identifier-only table.column reference."""

    if isinstance(value, Mapping):
        table = value.get("table_name", value.get("table"))
        column = value.get("column_name", value.get("column", value.get("name")))
        if table and column:
            value = f"{table}.{column}"
        else:
            return None
    if not isinstance(value, str):
        return None
    text = _safe_text(value, _COLUMN_REF_ITEM_LIMIT).strip()
    if (
        not text or "\r" in text or "\n" in text or "\t" in text
        or any(char in text for char in ";()[]{}=`")
    ):
        return None
    # Column diagnostics are deliberately narrower than table names: exactly
    # one table/column separator and no SQL, prose, URL or prompt content.
    if not re.fullmatch(r"[\w$-]{1,96}\.[\w$-]{1,96}", text, flags=re.UNICODE):
        return None
    return text


def _safe_column_refs(value: Any) -> tuple[list[str], bool]:
    """Extract bounded identifier-only column references."""

    if value is None:
        return [], False
    values: list[Any] = []
    if isinstance(value, Mapping):
        # ``protected_columns_by_table`` may be emitted by the retriever as a
        # table -> refs/column-name map.  Normalize it to table.column while
        # retaining only bounded identifiers.
        for table, columns in list(value.items())[:_COLUMN_REF_LIMIT]:
            if isinstance(columns, str):
                columns = [columns]
            if not isinstance(columns, (list, tuple, set, frozenset)):
                continue
            values.extend(
                {"table_name": table, "column_name": column}
                for column in list(columns)[:_COLUMN_REF_LIMIT]
            )
    elif isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return [], False
    truncated = len(values) > _COLUMN_REF_LIMIT
    refs: list[str] = []
    seen: set[str] = set()
    for item in values[:_COLUMN_REF_LIMIT]:
        ref = _safe_column_ref(item)
        if not ref or ref.casefold() in seen:
            continue
        seen.add(ref.casefold())
        refs.append(ref)
    return refs, truncated


def _opaque_signature(value: Any) -> Optional[str]:
    """Retain a schema fingerprint as an opaque, bounded signature."""

    if value is None:
        return None
    text = _safe_text(value, 256).strip()
    if not text:
        return None
    # Preserve a conventional digest for compatibility; hash free-form
    # fingerprints so table names or other metadata cannot leak into reports.
    if re.fullmatch(r"[0-9a-fA-F]{8,128}", text):
        return text[:128]
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _stage_is(record: PipelineInvocationRecord, *names: str) -> bool:
    return _stage_base(str(record.stage or "")) in set(names)


def _record_value(record: Any, key: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(key, default)
    return getattr(record, key, default)


def _record_reason(record: PipelineInvocationRecord | Mapping[str, Any]) -> Optional[str]:
    output_value = _record_value(record, "output_summary", {})
    output = output_value if isinstance(output_value, Mapping) else {}
    for key in _TRACE_REASON_KEYS:
        value = output.get(key)
        if value is not None and str(value).strip():
            return (
                _safe_text(value, 128).strip().lower()
                .replace("-", "_").replace(" ", "_")
            )
    return None


def _record_source(record: PipelineInvocationRecord | Mapping[str, Any]) -> Optional[str]:
    output_value = _record_value(record, "output_summary", {})
    output = output_value if isinstance(output_value, Mapping) else {}
    for key in _TRACE_SOURCE_KEYS:
        value = output.get(key)
        if value is not None and str(value).strip():
            return _safe_text(value, 96).strip()
    return None


def diagnose_trace(  # pylint: disable=too-many-branches,too-many-locals,too-many-boolean-expressions
    records: Iterable[PipelineInvocationRecord | Mapping[str, Any]],
    *,
    issue_tags: Iterable[str] = (),
) -> dict[str, Any]:
    """Build a small, safe diagnosis contract from an evaluation trace.

    The returned categories are intentionally multi-label: a deterministic
    probe can also be the consequence of a retrieval convergence failure.  The
    first category in ``primary_category`` follows a stable precedence so a
    Markdown report can present one concise headline per case.
    """

    records = list(records)
    categories: set[str] = set()
    reasons: list[str] = []
    sources: list[str] = []
    recovered = False
    tags = {str(tag).lower() for tag in issue_tags}
    for record in records:
        output_value = _record_value(record, "output_summary", {})
        output = output_value if isinstance(output_value, Mapping) else {}
        reason = _record_reason(record)
        source = _record_source(record)
        if reason and reason not in reasons and reason in _REPLAN_REASONS:
            reasons.append(reason)
        source_key = source.strip().lower() if source else None
        if source_key and source_key not in sources and source_key in {
            "initial_schema", "rewrite_retrieval", "neighbor", "fallback", "final_schema",
        }:
            sources.append(source_key)
        stage = _stage_base(str(_record_value(record, "stage", "") or "")).lower()
        status = (
            str(_record_value(record, "status", "") or "").lower()
            .replace("-", "_").replace(" ", "_")
        )
        error_code = str(_record_value(record, "error_code", "") or "").lower()
        provider_code = str(output.get("provider_code") or "").lower()
        cause_type = str(output.get("cause_type") or "").lower()
        terminal = status in _TERMINAL_ERROR_STATUSES or bool(_record_value(record, "error_code"))

        schema_stage = stage in {
            "schema_retrieval", "schema_reexploration", "schema_replan", "retrieval_replan",
        }
        technical_retrieval = bool(
            schema_stage
            and (
                reason in _RETRIEVAL_TECHNICAL_REASONS
                or source_key == "fallback"
            )
        )
        if (
            reason == "supplementary_retrieval_error"
            or technical_retrieval
            or schema_stage
            and terminal
            or stage == "schema_retrieval"
            and any(
                token in f"{error_code} {provider_code} {cause_type}"
                for token in ("timeout", "provider", "retrieval", "context_fanout")
            )
            or stage == "schema_retrieval"
            and str(output.get("method") or "").lower() in {"database_metadata", "fallback"}
            and str(output.get("status") or "").lower() in _TERMINAL_ERROR_STATUSES
        ):
            categories.add("retrieval technical failure")
        if technical_retrieval and not terminal:
            recovered = True
        if reason in _REPLAN_REASONS - {"supplementary_retrieval_error", "analysis_still_not_translatable"}:
            categories.add("retrieval quality/convergence failure")
        if reason == "analysis_still_not_translatable":
            categories.add("analysis or structured-output failure")
        deterministic = output.get("deterministic_probe") is True or (
            str(output.get("method") or "").lower() == "deterministic_probe"
        )
        if stage == "analysis_fallback" and deterministic:
            categories.add("deterministic probe")
        if (
            stage in {"analysis", "analysis_fallback", "semantic_repair", "response"}
            and terminal
            or any(token in tags for token in {
                "missing_final_sql", "analysis_failed", "analysis_timeout",
                "response_format_failed", "sql_parse_failed", "structured_output_failed",
            })
        ):
            categories.add("analysis or structured-output failure")
        if stage == "execution" and terminal:
            categories.add("execution failure")
    if any(
        tag.startswith("result_mismatch")
        or "semantic" in tag
        or tag in {"column_mismatch", "row_count_mismatch"}
        for tag in tags
    ):
        categories.add("semantic mismatch")
    if any(
        any(token in tag for token in ("execution_error", "sql_runner_error", "sql_execution"))
        for tag in tags
    ):
        categories.add("execution failure")

    precedence = (
        "deterministic probe", "execution failure", "semantic mismatch",
        "analysis or structured-output failure", "retrieval technical failure",
        "retrieval quality/convergence failure",
    )
    ordered = [category for category in precedence if category in categories]
    reason_text = ", ".join(reasons[:4])
    source_text = ", ".join(sources[:4])
    parts = [ordered[0] if ordered else "no trace diagnosis"]
    if recovered:
        parts.append("recovery=recovered")
    if reason_text:
        parts.append(f"reason={reason_text}")
    if source_text:
        parts.append(f"source={source_text}")
    return {
        "primary_category": ordered[0] if ordered else None,
        "categories": ordered,
        "reasons": reasons[:8],
        "sources": sources[:8],
        "recovered": recovered,
        "recovery_status": "recovered" if recovered else None,
        "summary": "; ".join(parts),
    }


def _sql_signature(sql: Any) -> str:
    if not sql:
        return ""
    # The SQL itself is intentionally not put into event summaries.  The
    # final SQL is retained separately for an injected SQL runner.
    return hashlib.sha256(_safe_text(sql, _SQL_LIMIT).encode("utf-8")).hexdigest()


def _bounded_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, (list, tuple, set)):
        return {"count": len(value)}
    if isinstance(value, Mapping):
        return {"keys": sorted(str(key) for key in value)[:32], "count": len(value)}
    return _safe_text(value)


def _safe_duration(value: Any) -> float:
    """Normalize a metadata timing while retaining zero as missing sentinel."""

    duration = _effective_duration(value)
    return duration if duration is not None else 0.0


def _stage_base(stage: str) -> str:
    """Remove the duplicate suffix used by ``PipelineTrace.stage_timings``."""

    return re.sub(r"#\d+$", "", stage)


def _copy_trace_diagnostics(event: Any, output: dict[str, Any]) -> None:
    """Copy only bounded schema/replan diagnostics from an event or payload."""

    reason = None
    for key in _TRACE_REASON_KEYS:
        value = _event_value(event, key)
        if value is not None and str(value).strip():
            safe_reason = _safe_text(value, 128).strip()
            if safe_reason:
                output[key] = safe_reason
                reason = safe_reason
                break
    if reason and "reason" not in output:
        output["reason"] = reason

    source = None
    for key in _TRACE_SOURCE_KEYS:
        value = _event_value(event, key)
        if value is not None and str(value).strip():
            safe_source = _safe_text(value, 96).strip()
            if safe_source:
                output[key] = safe_source
                source = safe_source
                break
    if source and "source" not in output:
        output["source"] = source

    for key in _TRACE_COUNT_KEYS:
        value = _event_value(event, key)
        if value is None:
            continue
        parsed = _safe_nonnegative_int(value)
        if parsed is not None:
            output[key] = parsed
    for key in _TRACE_FLAG_KEYS:
        value = _event_value(event, key)
        if isinstance(value, bool):
            output[key] = value
    for key in _TRACE_STRING_KEYS:
        value = _event_value(event, key)
        if value is not None and not isinstance(value, (Mapping, list, tuple, set)):
            safe_string = _safe_text(value, 128).strip()
            if safe_string:
                output[key] = safe_string
    for key in _TRACE_SIGNATURE_KEYS:
        signature = _opaque_signature(_event_value(event, key))
        if signature:
            output[f"{key}_signature"] = signature

    for key in _TABLE_NAME_KEYS:
        raw_value = _event_value(event, key)
        if raw_value is None:
            continue
        names, truncated = _safe_table_names(raw_value)
        output[key] = names
        if truncated:
            output[f"{key}_truncated"] = True

    for key in _COLUMN_REF_KEYS + ("protected_columns_by_table",):
        raw_value = _event_value(event, key)
        if raw_value is None:
            continue
        refs, truncated = _safe_column_refs(raw_value)
        output[key] = refs
        if truncated:
            output[f"{key}_truncated"] = True

    # Canonical aliases make reports independent of the producer's historical
    # naming while retaining the original allow-listed key when present.
    aliases = {
        "returned_table_names": (
            "returned_table_names", "retrieved_table_names", "selected_table_names",
            "candidate_table_names",
        ),
        "new_table_names": ("new_table_names", "added_table_names", "new_tables"),
        "final_schema_table_names": (
            "final_schema_table_names", "final_tables", "selected_tables", "table_names",
        ),
        "matched_column_refs": (
            "matched_column_refs", "returned_column_refs", "candidate_column_refs",
        ),
        "protected_column_refs": (
            "protected_column_refs", "matched_column_refs",
        ),
        "new_column_refs": ("new_column_refs",),
        "dropped_protected_column_refs": ("dropped_protected_column_refs",),
    }
    for canonical, candidates in aliases.items():
        if canonical in output:
            continue
        for candidate in candidates:
            if candidate in output:
                output[canonical] = list(output[candidate])
                if f"{candidate}_truncated" in output:
                    output[f"{canonical}_truncated"] = True
                break


def merge_stage_timings(
    records: list[PipelineInvocationRecord],
    stage_timings: Mapping[str, Any],
) -> list[PipelineInvocationRecord]:
    """Attach final QueryResult timings to the safe event trace.

    Legacy stream events do not carry the internal ``StageTrace`` duration;
    the final ``QueryResult.metadata.stage_timings`` does.  Merge timings into
    matching event records where possible and add a bounded synthetic record
    for stages that had no public event.  This keeps the evaluation contract
    useful for both old and V2 traces without exposing raw payloads.
    """

    if not isinstance(stage_timings, Mapping):
        return records
    merged = list(records)
    used: set[int] = set()
    for raw_stage, raw_duration in list(stage_timings.items())[:64]:
        stage = _safe_text(raw_stage, 128).strip()
        if not stage:
            continue
        duration = _safe_duration(raw_duration)
        base = _stage_base(stage)
        suffix = re.search(r"#(\d+)$", stage)
        ordinal = int(suffix.group(1)) if suffix else 1
        valid_records = [
            record for record in merged
            if _stage_base(record.stage) == base
            and _safe_duration(record.duration_ms) > 0
        ]
        if len(valid_records) >= ordinal:
            continue
        candidates = [
            index for index, record in enumerate(merged)
            if index not in used
            and _stage_base(record.stage) == base
            and record.duration_ms <= 0
        ]
        if candidates:
            index = candidates[0]
            used.add(index)
            merged[index] = merged[index].model_copy(update={"duration_ms": duration})
            continue
        merged.append(PipelineInvocationRecord(
            stage=stage,
            status="success" if duration > 0 else "unknown",
            duration_ms=duration,
            input_summary={"timing_source": "query_result_metadata"},
        ))
    return merged


def _event_type(event: Any) -> str:
    if isinstance(event, Mapping):
        return str(event.get("type") or event.get("event_type") or "unknown")
    return str(getattr(event, "type", None) or getattr(event, "event_type", None) or "unknown")


def _event_value(event: Any, key: str, default: Any = None) -> Any:
    if isinstance(event, Mapping):
        if key in event:
            return event[key]
        payload = event.get("payload")
        if isinstance(payload, Mapping) and key in payload:
            return payload[key]
        return default
    value = getattr(event, key, default)
    if value is not default:
        return value
    payload = getattr(event, "payload", None)
    if isinstance(payload, Mapping) and key in payload:
        return payload[key]
    return default


def _event_duration(event: Any) -> Any:
    """Read a safe duration from an event or its bounded diagnostics map."""

    value = _event_value(event, "duration_ms")
    if value is not None:
        return value
    for container_key in ("diagnostics", "trace_metadata", "metadata"):
        container = _event_value(event, container_key)
        if isinstance(container, Mapping) and "duration_ms" in container:
            return container["duration_ms"]
    return None


class PipelineEventAdapter:  # pylint: disable=too-many-instance-attributes
    """Turn online events and a final ``QueryResult`` into safe summaries."""

    def __init__(self, *, request_id: Optional[str] = None):
        self.request_id = _safe_text(request_id, 128) if request_id else None
        self.records: list[PipelineInvocationRecord] = []
        self.event_types: list[str] = []
        self.agent_sql: Optional[str] = None
        self.final_sql: Optional[str] = None
        self.error_code: Optional[str] = None
        self.error_message: Optional[str] = None
        self.initial_error_code: Optional[str] = None
        self.healer_error_code: Optional[str] = None
        self._metadata: dict[str, Any] = {}

    def consume(self, event: Any) -> None:
        """Consume one SSE-like dictionary without retaining raw payloads."""

        # ``collect_result`` exposes a private sentinel.  Accepting it here
        # keeps the adapter useful to callers that simply pass through the
        # complete run_query stream.
        if event.__class__.__name__ == "_Final" and hasattr(event, "value"):
            self.consume_final(event.value)
            return
        event_type = _event_type(event)
        if not event_type:
            event_type = "unknown"
        self.event_types.append(event_type)
        if event_type == "analysis_fallback":
            self._metadata["analysis_fallback_count"] = int(
                self._metadata.get("analysis_fallback_count", 0) or 0
            ) + 1
        if not self.request_id:
            event_request_id = _event_value(event, "request_id")
            if event_request_id:
                self.request_id = _safe_text(event_request_id, 128)

        stage, status, output = self._summarize(event_type, event)
        output["request_id"] = self.request_id
        duration_ms = _safe_duration(_event_duration(event))
        error_code = _event_value(event, "error_code") or _event_value(event, "code")
        initial_error_code = _event_value(event, "initial_error_code")
        healer_error_code = _event_value(event, "healer_error_code")
        if initial_error_code:
            self.initial_error_code = _safe_text(initial_error_code, 128)
        if healer_error_code:
            self.healer_error_code = _safe_text(healer_error_code, 128)
        # An event may carry a diagnostic code without failing the request.
        # Semantic-repair observe mode is one example: it records why the
        # optional repair was skipped, then deliberately continues with the
        # original SQL.  Keep that code on the event record for diagnostics,
        # but promote it to the invocation only when the summarized event is
        # terminal.  Otherwise a successfully executed SQL is reported as a
        # pipeline failure by the benchmark runner.
        if error_code and status.lower() in _TERMINAL_ERROR_STATUSES:
            self.error_code = _safe_text(error_code, 128)
        message = _event_value(event, "message")
        if event_type == "error" and message:
            self.error_message = _safe_text(message)
        self.records.append(
            PipelineInvocationRecord(
                stage=stage,
                status=status,
                duration_ms=duration_ms,
                input_summary={"event_type": event_type, "request_id": self.request_id},
                output_summary=output,
                error_code=_safe_text(error_code, 128) if error_code else None,
            )
        )

    def consume_final(self, result: Any) -> None:
        """Consume a QueryResult-like value and retain only bounded metadata."""

        sql = _event_value(result, "sql_query", "")
        if sql:
            safe_sql = _safe_text(sql, _SQL_LIMIT)
            self.final_sql = safe_sql
            if not self.agent_sql:
                self.agent_sql = safe_sql
        error_message = _event_value(result, "error_message")
        if error_message:
            self.error_message = _safe_text(error_message)
            self.error_code = self.error_code or "pipeline_error"
        rows = _event_value(result, "results", [])
        columns: list[str] = []
        row_count: Optional[int] = None
        if isinstance(rows, (list, tuple)):
            row_count = len(rows)
            if rows and isinstance(rows[0], Mapping):
                columns = [str(key) for key in rows[0].keys()][:64]
        elif rows is not None:
            row_count = int(_event_value(rows, "row_count", 0) or 0)
        metadata = _event_value(result, "metadata")
        metadata_initial = _event_value(metadata, "initial_error_code") if metadata else None
        metadata_healer = _event_value(metadata, "healer_error_code") if metadata else None
        metadata_execution = _event_value(metadata, "execution_error_code") if metadata else None
        if metadata_initial:
            self.initial_error_code = _safe_text(metadata_initial, 128)
        if metadata_healer:
            self.healer_error_code = _safe_text(metadata_healer, 128)
        if metadata_execution and not self.error_code:
            self.error_code = _safe_text(metadata_execution, 128)
        stage_timings = _event_value(metadata, "stage_timings", {}) if metadata else {}
        self._metadata.update({
            "request_id": self.request_id or _event_value(result, "request_id"),
            "sql_signature": _sql_signature(sql),
            "row_count": row_count if row_count is not None else 0,
            "columns": columns,
            "result_truncated": bool(_event_value(result, "result_truncated", False)),
            "initial_error_code": self.initial_error_code,
            "healer_error_code": self.healer_error_code,
            "execution_error_code": self.error_code,
        })
        if isinstance(stage_timings, Mapping):
            self._metadata["stage_timings"] = {
                _safe_text(key, 128): _safe_duration(value)
                for key, value in list(stage_timings.items())[:64]
            }
        final_output = {
            "request_id": self.request_id,
            "sql_signature": _sql_signature(sql),
            "row_count": row_count if row_count is not None else 0,
            "columns": columns,
            "truncated": bool(_event_value(result, "result_truncated", False)),
        }
        # A few invokers attach the final schema snapshot to QueryResult
        # metadata instead of emitting a separate event.  Copy only the same
        # bounded diagnostics used for ordinary schema events.
        _copy_trace_diagnostics(metadata, final_output)
        _copy_trace_diagnostics(result, final_output)
        self.records.append(
            PipelineInvocationRecord(
                stage="final_result",
                status="error" if self.error_message else "success",
                output_summary=final_output,
                error_code=self.error_code,
            )
        )

    def _summarize(  # pylint: disable=too-many-return-statements,too-many-branches,too-many-statements,too-many-locals
        self, event_type: str, event: Any,
    ) -> tuple[str, str, dict[str, Any]]:
        """Return stable stage/status/output fields for one event type."""

        output: dict[str, Any] = {}
        if event_type == "reasoning_step":
            message = _safe_text(_event_value(event, "message"))
            lowered = message.lower()
            declared_stage = _event_value(event, "stage")
            if declared_stage:
                # Internal V2 events carry the authoritative stage name.  Do
                # not let a free-form legacy message (for example one that
                # mentions SQL while reporting a response stage) overwrite it.
                stage = _safe_text(declared_stage, 128)
            else:
                stage = "response" if "user-friendly" in lowered else "reasoning"
                if "database context" in lowered:
                    stage = "database_context"
                elif "relevancy" in lowered or "relevance" in lowered:
                    stage = "relevancy"
                elif "schema" in lowered:
                    stage = "schema_retrieval"
                elif "sql" in lowered:
                    stage = "analysis"
            output["message"] = message
            _copy_trace_diagnostics(event, output)
            return stage, "success", output
        if event_type in {"stage_started", "stage_completed"}:
            declared_stage = _event_value(event, "stage") or _event_value(event, "name")
            stage = _safe_text(declared_stage, 128) if declared_stage else "event"
            raw_status = _event_value(event, "status")
            status = _safe_text(raw_status, 64) if raw_status else (
                "running" if event_type == "stage_started" else "success"
            )
            if event_type == "stage_completed":
                output["duration_ms"] = _safe_duration(
                    _event_value(event, "duration_ms"),
                )
                # Keep only the small retry/timeout vocabulary consumed by
                # the evaluation aggregator.  V2 stage payloads are already
                # sanitized, but this allow-list also protects legacy
                # dictionary callers from copying arbitrary fields.
                for key in (
                    "retry_count", "retries", "retry_attempts", "retry",
                    "retried", "attempts", "total_attempts", "model_attempts",
                    "timed_out", "timeout", "timeout_count", "timeouts",
                ):
                    value = _event_value(event, key)
                    if value is not None:
                        output[key] = _bounded_scalar(value)
            _copy_trace_diagnostics(event, output)
            return stage, status, output
        if event_type in {
            "schema_retrieval", "schema_replan", "retrieval_replan",
            "schema_diagnostic",
        }:
            declared_stage = _event_value(event, "stage")
            stage = _safe_text(declared_stage, 128) if declared_stage else "schema_retrieval"
            raw_status = _event_value(event, "status")
            status = _safe_text(raw_status, 64) if raw_status else "success"
            _copy_trace_diagnostics(event, output)
            return stage, status, output
        if event_type == "schema_reexploration":
            _copy_trace_diagnostics(event, output)
            # Producers historically used ``num_new_tables`` while the
            # evaluation adapter expected ``new_table_count``.  Preserve both
            # names and synthesize the missing alias so every report exposes
            # the same addition count.
            if "new_table_count" not in output and "num_new_tables" in output:
                output["new_table_count"] = output["num_new_tables"]
            if "num_new_tables" not in output and "new_table_count" in output:
                output["num_new_tables"] = output["new_table_count"]
            return "schema_reexploration", "success", output
        if event_type == "schema_fallback":
            # Retrieval fallback is a recovery observation.  Only bounded
            # provenance and counts are copied; no provider exception,
            # connection URL, or SQL text belongs in the evaluation trace.
            _copy_trace_diagnostics(event, output)
            for key in ("reason", "method", "status"):
                value = _event_value(event, key)
                if value is not None:
                    output[key] = _safe_text(value, 128)
            for key in ("table_count", "column_count"):
                value = _event_value(event, key)
                parsed = _bounded_scalar(value)
                if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
                    output[key] = max(0, int(parsed))
            value = _event_value(event, "truncated")
            if isinstance(value, bool):
                output["truncated"] = value
            self._metadata["schema_fallback_count"] = int(
                self._metadata.get("schema_fallback_count", 0) or 0,
            ) + 1
            return "schema_retrieval", "success", output
        if event_type == "semantic_repair":
            # Semantic repair is advisory in observe mode.  Its error code
            # must remain attached to this event for diagnosis, but must not
            # turn an otherwise executable SQL invocation into a pipeline
            # failure.  Keep the complete, bounded diagnostic contract here;
            # the delivery event has already applied the same allow-list.
            for key in (
                "status", "reason", "mode", "repair_method", "repair_attempts",
                "accepted", "intent_clear", "original_sql_signature",
                "final_sql_signature", "cause_type", "provider_code",
                "status_code", "retryable", "attempts", "reason_detail",
                "violation_codes", "repairable_violation_codes",
            ):
                value = _event_value(event, key)
                if value is None:
                    continue
                if key in {
                    "status", "reason", "mode", "repair_method", "cause_type",
                    "provider_code", "reason_detail", "original_sql_signature",
                    "final_sql_signature",
                }:
                    output[key] = _safe_text(value, 256)
                elif key in {"status_code", "repair_attempts", "attempts"}:
                    parsed = _bounded_scalar(value)
                    if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
                        output[key] = max(0, int(parsed))
                elif key in {"accepted", "intent_clear", "retryable"}:
                    if isinstance(value, bool):
                        output[key] = value
                elif key in {"violation_codes", "repairable_violation_codes"}:
                    if isinstance(value, (list, tuple)):
                        output[key] = [_safe_text(item, 96) for item in value[:32]]
            _copy_trace_diagnostics(event, output)
            # A failed optional repair is intentionally summarized as a
            # successful/advisory stage.  ``consume`` still stores the event
            # error_code, while only terminal status promotes it globally.
            return "semantic_repair", "success", output
        if event_type == "analysis_fallback":
            # Fallback is a recovery observation, not a pipeline failure.  A
            # successful fallback has a SQL signature only; the query itself
            # must never enter the evaluation trace.
            for key in (
                "reason", "method", "status", "sql_signature",
            ):
                value = _event_value(event, key)
                if value is not None:
                    output[key] = _safe_text(value, 256)
            for key in ("attempts",):
                value = _event_value(event, key)
                parsed = _bounded_scalar(value)
                if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
                    output[key] = max(0, int(parsed))
            value = _event_value(event, "deterministic_probe")
            if isinstance(value, bool):
                output["deterministic_probe"] = value
            _copy_trace_diagnostics(event, output)
            return "analysis_fallback", "success", output
        if event_type == "sql_query":
            sql = _event_value(event, "sql_query") or _event_value(event, "sql")
            if sql:
                self.agent_sql = _safe_text(sql, _SQL_LIMIT)
            output["sql_signature"] = _sql_signature(sql)
            for key in ("confidence", "is_valid", "missing_information", "ambiguities"):
                value = _event_value(event, key)
                if value is not None:
                    output[key] = _bounded_scalar(value)
            _copy_trace_diagnostics(event, output)
            return "analysis", "success", output
        if event_type in {"sql_governance", "destructive_confirmation"}:
            for key in ("status", "allowed", "phase", "stable_error_code", "operation_type", "requires_confirmation"):
                value = _event_value(event, key)
                if value is not None:
                    output[key] = _bounded_scalar(value)
            decision = _event_value(event, "decision")
            if isinstance(decision, Mapping):
                output["decision_keys"] = sorted(str(key) for key in decision)[:32]
            status = "error" if (
                event_type == "sql_governance" and output.get("allowed") is False
            ) else "success"
            return "governance", status, output
        if event_type in {"healing_success", "healing_failed"}:
            sql = _event_value(event, "healed_sql") or _event_value(event, "sql_query")
            if sql:
                # Keep the final candidate SQL available to the injected
                # evaluator; the event record below contains only its digest.
                self.agent_sql = _safe_text(sql, _SQL_LIMIT)
            output["sql_signature"] = _sql_signature(sql)
            attempts = _event_value(event, "attempts")
            if attempts is not None:
                output["attempts"] = _bounded_scalar(attempts)
            for key in ("initial_error_code", "healer_error_code", "execution_error_code"):
                value = _event_value(event, key)
                if value is not None:
                    output[key] = _safe_text(value, 128)
            return "healing", "error" if event_type == "healing_failed" else "success", output
        if event_type == "query_result":
            rows = _event_value(event, "data", [])
            row_count = len(rows) if isinstance(rows, (list, tuple)) else 0
            columns = list(rows[0].keys())[:64] if rows and isinstance(rows[0], Mapping) else []
            output.update({"row_count": row_count, "columns": [str(item) for item in columns]})
            return "execution", "success", output
        if event_type == "result_truncated":
            output["row_limit"] = _bounded_scalar(_event_value(event, "row_limit"))
            return "execution", "success", output
        if event_type == "error":
            output["message"] = _safe_text(_event_value(event, "message"))
            # These values are produced by Pipeline V2's allow-listed
            # diagnostic classifier.  Never copy arbitrary exception fields.
            for key in (
                "cause_type", "provider_code", "status_code", "retryable",
                "attempts", "reason_detail",
                "initial_error_code", "healer_error_code", "execution_error_code",
            ):
                value = _event_value(event, key)
                if key in {
                    "cause_type", "provider_code", "initial_error_code",
                    "healer_error_code", "execution_error_code", "reason_detail",
                } and isinstance(value, str):
                    output[key] = _safe_text(value, 128)
                elif key == "status_code" and isinstance(value, int):
                    output[key] = value
                elif key == "retryable" and isinstance(value, bool):
                    output[key] = value
                elif key == "attempts":
                    parsed = _bounded_scalar(value)
                    if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
                        output[key] = max(0, int(parsed))
            _copy_trace_diagnostics(event, output)
            return "error", "error", output
        if event_type == "followup_questions":
            output["question_count"] = len(_event_value(event, "questions", []) or [])
            message = _event_value(event, "message")
            if message:
                output["message"] = _safe_text(message, _TEXT_LIMIT)
            return "response", "success", output
        if event_type == "ai_response":
            output["response_length"] = len(str(_event_value(event, "message", "") or ""))
            return "response", "success", output
        declared_stage = _event_value(event, "stage")
        if declared_stage:
            return _safe_text(declared_stage, 128), "success", output
        return "event", "success", output

    def to_invocation(self) -> PipelineInvocation:
        """Return a Pydantic invocation contract with no raw event payloads."""

        metadata = {
            "request_id": self.request_id,
            "event_types": sorted(set(self.event_types)),
            "initial_error_code": self.initial_error_code,
            "healer_error_code": self.healer_error_code,
            "execution_error_code": self.error_code,
            **self._metadata,
        }
        records = merge_stage_timings(
            self.records,
            metadata.get("stage_timings", {}),
        )
        diagnosis = diagnose_trace(records)
        metadata["trace_diagnosis"] = diagnosis
        # EvaluationRunner carries only ``events`` into each EvaluationResult;
        # attach the bounded headline to the result sentinel as well so the
        # JSON report remains diagnosable without retaining invocation metadata.
        enriched_records: list[PipelineInvocationRecord] = []
        for record in records:
            if _stage_base(record.stage) == "final_result":
                output_summary = dict(record.output_summary)
                output_summary.update({
                    "trace_diagnosis": diagnosis["summary"],
                    "diagnostic_categories": list(diagnosis["categories"]),
                    "diagnostic_reasons": list(diagnosis["reasons"]),
                    "diagnostic_sources": list(diagnosis["sources"]),
                })
                record = record.model_copy(update={"output_summary": output_summary})
            enriched_records.append(record)
        return PipelineInvocation(
            agent_sql=self.agent_sql,
            final_sql=self.final_sql or self.agent_sql,
            error_message=self.error_message,
            error_code=self.error_code,
            initial_error_code=self.initial_error_code,
            healer_error_code=self.healer_error_code,
            events=enriched_records,
            metadata=metadata,
        )


def adapt_pipeline_events(
    events: Iterable[Any],
    final_result: Any = None,
    *,
    request_id: Optional[str] = None,
) -> PipelineInvocation:
    """Adapt a complete event iterable and optional QueryResult sentinel."""

    adapter = PipelineEventAdapter(request_id=request_id)
    for event in events:
        adapter.consume(event)
    if final_result is not None:
        adapter.consume_final(final_result)
    return adapter.to_invocation()


__all__ = [
    "PipelineEventAdapter", "adapt_pipeline_events", "diagnose_trace",
    "merge_stage_timings",
]
