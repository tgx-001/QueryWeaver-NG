"""Immutable, request-scoped state for Pipeline V2 business stages."""
# pylint: disable=duplicate-code

from __future__ import annotations

import inspect
import hashlib
import re
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Callable, Literal, Mapping, Optional

from .models import (
    DatabaseContext,
    PipelineOutput,
    QueryInput,
    RetrievedContext,
    SqlCandidate,
    _bounded_text,
    _deep_thaw,
)


_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization|credential|dsn|url)"
    r"\s*[=:]\s*[^\s,;]+"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:password|api[_-]?key|token|secret|authorization|credential|dsn|"
    r"db[_-]?url|connection[_-]?string)"
)
_MAX_DEPTH = 6
_MAX_ITEMS = 512
_MAX_FIELDS = 512
_TEXT_LIMIT = 4000
_SQL_KEY_RE = re.compile(r"(?i)(?:^|_)(?:sql|statement|query_string)$")
_SQL_START_RE = re.compile(
    r"(?i)^\s*(?:select|with|insert|update|delete|merge|replace|truncate|alter|drop|create)\b",
)
_SQL_LINE_RE = re.compile(
    r"(?i)^\s*(?:```(?:sql)?\s*)?(?:select|with|insert|update|delete|merge|replace|truncate|alter|drop|create)\b",
)
BusinessTerminal = Literal[
    "none", "followup", "governance_rejected", "demo_write_blocked", "confirmation",
]


def _safe_text(value: Any, limit: int = _TEXT_LIMIT) -> str:
    text = str(value or "")
    text = _SECRET_RE.sub(r"\1=[redacted]", text)
    return _URL_RE.sub("[redacted-url]", text)[:limit]


def _safe_terminal_message(value: Any) -> str:
    """Keep client-facing status text while removing embedded SQL literals.

    Confirmation messages historically contain a human-readable SQL block.
    That block is an authorized delivery concern, not request-state metadata;
    state snapshots therefore replace SQL-looking lines with a marker.
    """

    text = _bounded_text(value, 4000)
    safe_lines: list[str] = []
    for line in text.splitlines():
        if _SQL_LINE_RE.match(line):
            safe_lines.append("[redacted-sql]")
        else:
            safe_lines.append(line)
    return "\n".join(safe_lines)


def _safe_value(  # pylint: disable=too-many-return-statements
    value: Any, *, key: Optional[str] = None, depth: int = 0,
) -> Any:
    """Bound state values while preserving useful schema/relevancy structure."""

    key_text = str(key or "")
    if _SENSITIVE_KEY_RE.search(key_text):
        return "[redacted]"
    if depth >= _MAX_DEPTH:
        return "[redacted-depth]"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, (item_key, item_value) in enumerate(value.items()):
            if index >= _MAX_FIELDS:
                result["[redacted-map-tail]"] = "[redacted]"
                break
            safe_key = _safe_text(item_key, 256)
            result[safe_key] = _safe_value(
                item_value, key=safe_key, depth=depth + 1,
            )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [
            _safe_value(item, depth=depth + 1)
            for item in items[:_MAX_ITEMS]
        ]
        if len(items) > _MAX_ITEMS:
            result.append("[redacted-list-tail]")
        return result
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _safe_text(value)


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _deep_freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _sql_signature(value: Any) -> str:
    """Return a stable opaque digest for a SQL value, never the SQL itself."""

    normalized = " ".join(str(value or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _is_sql_value(key: Any, value: Any) -> bool:
    key_text = str(key or "").strip().lower()
    return bool(
        _SQL_KEY_RE.search(key_text)
        or key_text in {"sql", "sql_query", "statement", "query_string"}
        or (key_text == "query" and isinstance(value, str) and _SQL_START_RE.match(value))
    )


def _analysis_snapshot(value: Any, *, depth: int = 0) -> Any:
    """Keep analysis metadata useful while replacing every SQL field by a digest."""

    if depth >= _MAX_DEPTH:
        return "[redacted-depth]"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, (item_key, item_value) in enumerate(value.items()):
            if index >= _MAX_FIELDS:
                result["[redacted-map-tail]"] = "[redacted]"
                break
            safe_key = _safe_text(item_key, 256)
            if _is_sql_value(item_key, item_value):
                if isinstance(item_value, str) and item_value.strip():
                    result["sql_signature"] = _sql_signature(item_value)
                continue
            result[safe_key] = _analysis_snapshot(item_value, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [_analysis_snapshot(item, depth=depth + 1) for item in items[:_MAX_ITEMS]]
        if len(items) > _MAX_ITEMS:
            result.append("[redacted-list-tail]")
        return result
    return _safe_value(value, depth=depth)


def _governance_snapshot(value: Any) -> dict[str, Any]:
    """Extract only stable, SQL-free governance decision fields."""

    if not isinstance(value, Mapping):
        return {"status": "failed", "allowed": False, "error_code": "invalid_decision"}
    result: dict[str, Any] = {}
    for key in (
        "enabled", "mode", "phase", "status", "allowed", "error_code",
        "stable_error_code", "signature", "core_signature", "violation_codes",
    ):
        if key in value:
            item = value[key]
            if key == "violation_codes" and isinstance(item, (list, tuple, set, frozenset)):
                item = [_safe_text(code, 128) for code in item]
            elif key in {"signature", "core_signature"}:
                item = _safe_text(item, 256)
            else:
                item = _safe_value(item)
            result[key] = item
    violations = value.get("violations")
    if "violation_codes" not in result and isinstance(violations, (list, tuple)):
        codes = []
        for violation in violations:
            if isinstance(violation, Mapping):
                code = violation.get("code")
            else:
                code = getattr(violation, "code", None)
            if code:
                codes.append(_safe_text(code, 128))
        result["violation_codes"] = codes
    return result


def _query_result_summary(value: Any) -> dict[str, Any]:
    """Summarize runtime rows without retaining their payload in state output."""

    if value is None:
        return {"row_count": 0, "truncated": False, "row_limit": None}
    try:
        row_count = len(value)
    except (TypeError, ValueError):
        row_count = 0
    return {
        "row_count": row_count,
        "truncated": bool(getattr(value, "truncated", False)),
        "row_limit": getattr(value, "row_limit", None),
    }


@dataclass(frozen=True, slots=True)  # pylint: disable=too-many-instance-attributes
class PipelineState:  # pylint: disable=too-many-instance-attributes
    """Immutable state passed between business stages.

    ``capability_bundle``, ``memory_tool`` and ``capability_release`` are
    runtime-only handles.  They are deliberately excluded from repr/equality
    and from :meth:`to_dict`; only their opaque reference is represented by
    ``DatabaseContext.connection_ref``.
    """

    query_input: QueryInput
    namespaced_graph_id: Optional[str] = None
    database_context: Optional[DatabaseContext] = None
    retrieved_context: RetrievedContext = field(default_factory=RetrievedContext)
    relevancy_result: Mapping[str, Any] = field(default_factory=dict)
    raw_schema_tables: tuple[Any, ...] = ()
    retrieval_summary: Mapping[str, Any] = field(default_factory=dict)
    metric_context: Optional[str] = None
    memory_context: Optional[str] = None
    semantic_context: Mapping[str, Any] = field(default_factory=dict)
    query_results: Any = field(default=None, repr=False, compare=False)
    execution_error_code: Optional[str] = None
    # Keep the first database failure and the subsequent healer failure as
    # separate diagnostics.  ``execution_error_code`` remains the legacy
    # final-error alias used by existing callers.
    initial_error_code: Optional[str] = None
    healer_error_code: Optional[str] = None
    execution_error_public_message: Optional[str] = None
    healing_attempts: int = 0
    terminal_message: Optional[str] = None
    final_output: Optional[PipelineOutput] = field(
        default=None, repr=False, compare=False,
    )
    analysis_result: Mapping[str, Any] = field(default_factory=dict)
    semantic_validation: Mapping[str, Any] = field(default_factory=dict)
    semantic_repair: Mapping[str, Any] = field(default_factory=dict)
    sql_candidate: Optional[SqlCandidate] = field(
        default=None, repr=False, compare=False,
    )
    replanning_rounds: int = 0
    supplementary_tables: tuple[str, ...] = ()
    governance_summary: Mapping[str, Any] = field(default_factory=dict)
    is_destructive: bool = False
    requires_confirmation: bool = False
    operation_type: Optional[str] = None
    business_terminal: BusinessTerminal = "none"
    capability_bundle: Any = field(default=None, repr=False, compare=False)
    memory_tool: Any = field(default=None, repr=False, compare=False)
    capability_release: Optional[Callable[..., Any]] = field(
        default=None, repr=False, compare=False,
    )

    def __post_init__(self) -> None:
        if not isinstance(self.query_input, QueryInput):
            raise ValueError("query_input must be a QueryInput")
        if self.namespaced_graph_id is not None:
            object.__setattr__(
                self, "namespaced_graph_id", _safe_text(self.namespaced_graph_id, 512),
            )
        safe_relevancy = _safe_value(self.relevancy_result)
        object.__setattr__(self, "relevancy_result", _deep_freeze(safe_relevancy))
        safe_tables = _safe_value(self.raw_schema_tables)
        # Keep the whole raw schema snapshot immutable, not just its outer
        # sequence.  Stages may pass nested mappings/lists from a loader, so
        # freezing only the tuple would still allow accidental mutation of a
        # request-scoped state snapshot.
        object.__setattr__(
            self,
            "raw_schema_tables",
            _deep_freeze(tuple(safe_tables or ())),
        )
        object.__setattr__(
            self,
            "retrieval_summary",
            _deep_freeze(_safe_value(self.retrieval_summary)),
        )
        if self.replanning_rounds < 0:
            raise ValueError("replanning_rounds must be non-negative")
        if self.healing_attempts < 0:
            raise ValueError("healing_attempts must be non-negative")
        if self.business_terminal not in {
            "none", "followup", "governance_rejected", "demo_write_blocked", "confirmation",
        }:
            raise ValueError("business_terminal is invalid")
        object.__setattr__(
            self, "analysis_result", _deep_freeze(_analysis_snapshot(self.analysis_result)),
        )
        object.__setattr__(
            self,
            "supplementary_tables",
            tuple(_safe_text(item, 256) for item in self.supplementary_tables),
        )
        object.__setattr__(
            self,
            "governance_summary",
            _deep_freeze(_governance_snapshot(self.governance_summary)),
        )
        if self.metric_context is not None:
            object.__setattr__(self, "metric_context", _safe_text(self.metric_context))
        if self.memory_context is not None:
            object.__setattr__(self, "memory_context", _safe_text(self.memory_context))
        object.__setattr__(
            self,
            "semantic_context",
            _deep_freeze(_safe_value(self.semantic_context)),
        )
        object.__setattr__(
            self,
            "semantic_validation",
            _deep_freeze(_safe_value(self.semantic_validation)),
        )
        object.__setattr__(
            self,
            "semantic_repair",
            _deep_freeze(_safe_value(self.semantic_repair)),
        )
        if self.operation_type is not None:
            object.__setattr__(self, "operation_type", _safe_text(self.operation_type, 64))
        if self.execution_error_code is not None:
            object.__setattr__(self, "execution_error_code", _safe_text(self.execution_error_code, 128))
        if self.initial_error_code is not None:
            object.__setattr__(self, "initial_error_code", _safe_text(self.initial_error_code, 128))
        if self.healer_error_code is not None:
            object.__setattr__(self, "healer_error_code", _safe_text(self.healer_error_code, 128))
        if self.execution_error_public_message is not None:
            object.__setattr__(
                self,
                "execution_error_public_message",
                _bounded_text(self.execution_error_public_message, 512),
            )
        if self.terminal_message is not None:
            object.__setattr__(self, "terminal_message", _safe_terminal_message(self.terminal_message))

    @property
    def query(self) -> QueryInput:
        """Compatibility alias for stages that call the request ``query``."""

        return self.query_input

    @property
    def database(self) -> Optional[DatabaseContext]:
        """Short alias for the database context boundary."""

        return self.database_context

    @property
    def retrieved(self) -> RetrievedContext:
        """Short alias for the retrieval context boundary."""

        return self.retrieved_context

    @property
    def relevance_result(self) -> Mapping[str, Any]:
        """US-spelling alias for callers that use ``relevance`` terminology."""

        return self.relevancy_result

    def evolve(self, **changes: Any) -> "PipelineState":
        """Return a new sanitized state snapshot with selected fields changed."""

        return replace(self, **changes)

    def __repr__(self) -> str:
        """Keep arbitrary question/schema text and runtime handles out of repr."""

        return (
            "PipelineState("
            f"request_id={_safe_text(self.query_input.request_id, 256)!r}, "
            f"graph_id={_safe_text(self.query_input.graph_id, 256)!r}, "
            f"namespaced_graph_id={_safe_text(self.namespaced_graph_id, 256)!r}, "
            f"has_database_context={self.database_context is not None}, "
            f"table_count={len(self.retrieved_context.tables)}, "
            f"business_terminal={self.business_terminal!r})"
        )

    async def release_runtime(self) -> None:
        """Release the opaque capability owned by this state, if any.

        The release callback is intentionally runtime-only and may be sync or
        async.  The underlying registry's remove operation is idempotent.
        """

        if self.capability_release is None or self.capability_bundle is None:
            return
        # Mark the callback consumed before invoking user code.  Cleanup may
        # be requested by both a stage and the orchestrator's outer finally;
        # this makes the state-owned release operation exactly-once even when
        # the callback itself raises.
        release = self.capability_release
        object.__setattr__(self, "capability_release", None)
        result = release(self.capability_bundle)
        if inspect.isawaitable(result):
            await result

    def to_dict(self) -> dict[str, Any]:
        """Serialize only safe request/stage data; runtime handles are omitted."""

        query = self.query_input
        database = self.database_context
        retrieved = self.retrieved_context
        return {
            "query_input": {
                "request_id": _safe_text(query.request_id, 256),
                "user_id": _safe_text(query.user_id, 256),
                "graph_id": _safe_text(query.graph_id, 256),
                "question": _safe_text(query.question),
                "conversation_id": _safe_text(query.conversation_id, 256)
                if query.conversation_id else None,
                "database_id": _safe_text(query.database_id, 256)
                if query.database_id else None,
                "chat_history": [_safe_text(item) for item in query.chat_history],
                "result_history": [_safe_text(item) for item in query.result_history],
                "instructions": _safe_text(query.instructions) if query.instructions else None,
                "use_user_rules": query.use_user_rules,
                "use_memory": query.use_memory,
            },
            "namespaced_graph_id": self.namespaced_graph_id,
            "database_context": (
                {
                    "database_id": database.database_id,
                    "database_type": database.database_type,
                    "connection_ref": database.connection_ref,
                    "capabilities": list(database.capabilities),
                    "dialect": database.dialect,
                    "db_description": _safe_text(database.db_description)
                    if database.db_description else None,
                    "user_rules": _safe_text(database.user_rules)
                    if database.user_rules else None,
                }
                if database is not None else None
            ),
            "retrieved_context": {
                "tables": [
                    {
                        "table_name": table.table_name,
                        "columns": list(table.columns),
                        "description": _safe_text(table.description)
                        if table.description else None,
                    }
                    for table in retrieved.tables
                ],
                "retrieval_source": retrieved.retrieval_source,
                "token_count": retrieved.token_count,
                "metric_context": _safe_text(retrieved.metric_context)
                if retrieved.metric_context else None,
                "memory_context": _safe_text(retrieved.memory_context)
                if retrieved.memory_context else None,
            },
            "relevancy_result": _deep_thaw(self.relevancy_result),
            "raw_schema_tables": _deep_thaw(self.raw_schema_tables),
            "retrieval_summary": _deep_thaw(self.retrieval_summary),
            "metric_context": self.metric_context,
            "memory_context": self.memory_context,
            "semantic_context": _deep_thaw(self.semantic_context),
            "query_results": _query_result_summary(self.query_results),
            "execution_error_code": self.execution_error_code,
            "initial_error_code": self.initial_error_code,
            "healer_error_code": self.healer_error_code,
            "execution_error_public_message": self.execution_error_public_message,
            "healing_attempts": self.healing_attempts,
            "terminal_message": self.terminal_message,
            "final_output": self.final_output.to_dict() if self.final_output else None,
            "analysis_result": _deep_thaw(self.analysis_result),
            "semantic_validation": _deep_thaw(self.semantic_validation),
            "semantic_repair": _deep_thaw(self.semantic_repair),
            "replanning_rounds": self.replanning_rounds,
            "supplementary_tables": list(self.supplementary_tables),
            "governance_summary": _deep_thaw(self.governance_summary),
            "is_destructive": self.is_destructive,
            "requires_confirmation": self.requires_confirmation,
            "operation_type": self.operation_type,
            "business_terminal": self.business_terminal,
        }


__all__ = ["BusinessTerminal", "PipelineState"]
