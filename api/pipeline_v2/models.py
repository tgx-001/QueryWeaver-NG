"""Pure data contracts for the opt-in Pipeline V2 foundation.

These models intentionally describe boundaries only.  They do not contain
database clients, connection strings, model clients, or Text2SQL business
logic.
"""
# PipelineOutput intentionally mirrors the flat public QueryResult contract;
# its many fields are part of that compatibility boundary.
# pylint: disable=too-many-instance-attributes

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import re
from types import MappingProxyType
from typing import Any, Generic, Literal, Mapping, Optional, TypeVar


StageStatus = Literal["success", "skipped", "rejected", "failed", "timed_out"]
T = TypeVar("T")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization)\s*[=:]\s*[^\s,;]+"
)
_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SQL_LINE_RE = re.compile(
    r"(?i)^\s*(?:```(?:sql)?\s*)?(?:select|with|insert|update|delete|merge|replace|truncate|alter|drop|create)\b",
)
_SQL_INLINE_RE = re.compile(
    r"(?i)\b(?:select\s+[^\n]+?\s+from|insert\s+[^\n]+?\s+into|"
    r"update\s+[^\n]+?\s+set|delete\s+[^\n]+?\s+from)\b[^\n]*",
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|password|secret|token|credential|authorization|url|dsn|connection)"
)
_SQL_KEY_RE = re.compile(r"(?i)^(?:sql|sql_query|statement|query_string)$")


def _bounded_text(value: Any, limit: int = 512) -> str:
    text = str(value or "")
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1=[redacted]", text)
    text = _URL_RE.sub("[redacted-url]", text)
    text = "\n".join(
        "[redacted-sql]" if _SQL_LINE_RE.match(line) else line
        for line in text.splitlines()
    )
    text = _SQL_INLINE_RE.sub("[redacted-sql]", text)
    return text[:limit]


def _safe_output_value(  # pylint: disable=too-many-return-statements
    value: Any, *, key: Optional[str] = None, depth: int = 0,
) -> Any:
    """Bound arbitrary governance/response metadata without retaining secrets."""

    key_text = str(key or "")
    if _SENSITIVE_KEY_RE.search(key_text):
        return "[redacted]"
    if depth >= 5:
        return "[redacted-depth]"
    if _SQL_KEY_RE.match(key_text):
        return "[redacted-sql]"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for index, (item_key, item_value) in enumerate(value.items()):
            if index >= 256:
                result["[redacted-map-tail]"] = "[redacted]"
                break
            safe_key = _bounded_text(item_key, 128)
            result[safe_key] = _safe_output_value(
                item_value, key=safe_key, depth=depth + 1,
            )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [
            _safe_output_value(item, depth=depth + 1)
            for item in items[:256]
        ]
        if len(items) > 256:
            result.append("[redacted-list-tail]")
        return result
    if isinstance(value, str):
        return _bounded_text(value, 2000)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _bounded_text(value, 2000)


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _deep_thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _deep_thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_deep_thaw(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)  # pylint: disable=too-many-instance-attributes
class QueryInput:  # pylint: disable=too-many-instance-attributes
    """Normalized user input passed between pipeline stages."""

    request_id: str
    user_id: str
    graph_id: str
    question: str
    conversation_id: Optional[str] = None
    database_id: Optional[str] = None
    chat_history: tuple[str, ...] = ()
    result_history: tuple[str, ...] = ()
    instructions: Optional[str] = None
    use_user_rules: bool = True
    use_memory: bool = True

    def __post_init__(self) -> None:
        if not self.request_id or not self.user_id or not self.graph_id:
            raise ValueError("request_id, user_id and graph_id are required")
        if not self.question or not self.question.strip():
            raise ValueError("question must not be empty")
        object.__setattr__(self, "chat_history", tuple(self.chat_history))
        object.__setattr__(self, "result_history", tuple(self.result_history))


@dataclass(frozen=True, slots=True)
class DatabaseContext:
    """Safe database capability context; it never accepts a DB URL field."""

    database_id: str
    database_type: str
    connection_ref: str
    capabilities: tuple[str, ...] = ()
    dialect: Optional[str] = None
    db_description: Optional[str] = None
    user_rules: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.database_id or not self.database_type or not self.connection_ref:
            raise ValueError("database_id, database_type and connection_ref are required")
        if "://" in self.connection_ref or "@" in self.connection_ref:
            raise ValueError("connection_ref must not contain a database URL or credentials")
        object.__setattr__(self, "capabilities", tuple(self.capabilities))


@dataclass(frozen=True, slots=True)
class TableContext:
    """A bounded table/column description selected for a query."""

    table_name: str
    columns: tuple[str, ...] = ()
    description: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.table_name:
            raise ValueError("table_name is required")
        object.__setattr__(self, "columns", tuple(self.columns))


@dataclass(frozen=True, slots=True)
class RetrievedContext:
    """Schema context returned by a retrieval stage."""

    tables: tuple[TableContext, ...] = ()
    retrieval_source: Optional[str] = None
    token_count: Optional[int] = None
    metric_context: Optional[str] = None
    memory_context: Optional[str] = None

    def __post_init__(self) -> None:
        if self.token_count is not None and self.token_count < 0:
            raise ValueError("token_count must be non-negative")
        object.__setattr__(self, "tables", tuple(self.tables))


@dataclass(frozen=True, slots=True)  # pylint: disable=too-many-instance-attributes
class PipelineOutput:
    """Immutable final output with an explicit authorized serialization boundary.

    ``repr`` and :meth:`to_dict` contain only SQL/result summaries.  Callers
    that are explicitly authorized to deliver the generated SQL and rows must
    use :meth:`authorized_dict` (or its ``to_authorized_dict`` alias).
    """

    sql: str = ""
    results: tuple[Any, ...] = ()
    ai_response: str = ""
    confidence: float = 0.0
    is_valid: bool = True
    is_destructive: bool = False
    requires_confirmation: bool = False
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    # ``error_code`` is the backwards-compatible final error.  These fields
    # preserve the initial SQL failure and healer failure independently so a
    # later timeout cannot erase the useful root cause.
    initial_error_code: Optional[str] = None
    healer_error_code: Optional[str] = None
    missing_information: str = ""
    ambiguities: str = ""
    explanation: str = ""
    replanning_rounds: int = 0
    supplementary_tables: tuple[str, ...] = ()
    result_truncated: bool = False
    result_row_limit: Optional[int] = None
    governance: Mapping[str, Any] = field(default_factory=dict)
    execution_time: float = 0.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if self.replanning_rounds < 0:
            raise ValueError("replanning_rounds must be non-negative")
        if self.result_row_limit is not None and self.result_row_limit < 0:
            raise ValueError("result_row_limit must be non-negative")
        object.__setattr__(self, "results", tuple(_deep_freeze(self.results)))
        object.__setattr__(self, "supplementary_tables", tuple(self.supplementary_tables))
        object.__setattr__(
            self,
            "governance",
            _deep_freeze(_safe_output_value(dict(self.governance))),
        )
        for field_name in ("error_code", "initial_error_code", "healer_error_code"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, _bounded_text(value, 128))
        object.__setattr__(self, "error_message", _bounded_text(self.error_message) if self.error_message else None)
        object.__setattr__(self, "ai_response", _bounded_text(self.ai_response, 4000))
        object.__setattr__(self, "missing_information", _bounded_text(self.missing_information, 2000))
        object.__setattr__(self, "ambiguities", _bounded_text(self.ambiguities, 2000))
        object.__setattr__(self, "explanation", _bounded_text(self.explanation, 4000))

    @property
    def row_count(self) -> int:
        """Number of rows, without materializing or exposing their contents."""

        return len(self.results)

    @property
    def sql_signature(self) -> str:
        """Stable digest used by safe logs and trace summaries."""

        normalized = " ".join(self.sql.split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16] if normalized else ""

    @property
    def error(self) -> Optional[str]:
        """Compatibility alias for the flat QueryResult error field."""

        return self.error_message

    def __repr__(self) -> str:
        return (
            "PipelineOutput("
            f"sql_present={bool(self.sql.strip())}, row_count={self.row_count}, "
            f"is_valid={self.is_valid}, error_code={self.error_code!r})"
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a bounded internal summary; SQL and row payloads are omitted."""

        return {
            "sql_signature": self.sql_signature,
            "row_count": self.row_count,
            "ai_response": self.ai_response,
            "confidence": self.confidence,
            "is_valid": self.is_valid,
            "is_destructive": self.is_destructive,
            "requires_confirmation": self.requires_confirmation,
            "error_code": self.error_code,
            "initial_error_code": self.initial_error_code,
            "healer_error_code": self.healer_error_code,
            "error": self.error_message,
            "error_message": self.error_message,
            "missing_information": self.missing_information,
            "ambiguities": self.ambiguities,
            "explanation": self.explanation,
            "replanning_rounds": self.replanning_rounds,
            "supplementary_tables": list(self.supplementary_tables),
            "result_truncated": self.result_truncated,
            "result_row_limit": self.result_row_limit,
            "governance": _deep_thaw(self.governance),
            "execution_time": self.execution_time,
        }

    def authorized_dict(self) -> dict[str, Any]:
        """Explicitly materialize SQL and rows for an authorized client."""

        result = self.to_dict()
        result.update({
            "sql": self.sql,
            "sql_query": self.sql,
            "results": _deep_thaw(self.results),
        })
        return result

    def to_authorized_dict(self) -> dict[str, Any]:
        """Alias emphasizing that the payload crosses a delivery boundary."""

        return self.authorized_dict()


@dataclass(frozen=True, slots=True)
class ReplanningState:
    """Bounded state for schema re-exploration rounds."""

    current_round: int = 0
    max_rounds: int = 0
    explored_tables: tuple[str, ...] = ()
    reason: Optional[str] = None

    def __post_init__(self) -> None:
        if self.current_round < 0 or self.max_rounds < 0:
            raise ValueError("replanning rounds must be non-negative")
        if self.current_round > self.max_rounds:
            raise ValueError("current_round cannot exceed max_rounds")
        object.__setattr__(self, "explored_tables", tuple(self.explored_tables))


@dataclass(frozen=True, slots=True)
class SqlCandidate:  # pylint: disable=too-many-instance-attributes
    """A candidate SQL value; event payloads use its signature instead."""

    sql: str
    dialect: str
    source: str = "generated"
    signature: Optional[str] = None
    confidence: float = 0.0
    explanation: Optional[str] = None
    missing_information: Optional[str] = None
    ambiguities: Optional[str] = None
    replanning: Optional[ReplanningState] = None

    def __post_init__(self) -> None:
        if not self.sql or not self.sql.strip():
            raise ValueError("sql must not be empty")
        if not self.dialect:
            raise ValueError("dialect is required")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class PipelineError(Exception):
    """Stable public error contract; ``cause`` is intentionally not serialized."""

    code: str
    stage: str
    retryable: bool
    public_message: str
    cause: Optional[BaseException] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.code or not self.stage:
            raise ValueError("PipelineError code and stage are required")
        object.__setattr__(self, "public_message", _bounded_text(self.public_message))
        Exception.__init__(self, self.public_message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": self.stage,
            "retryable": self.retryable,
            "public_message": self.public_message,
        }


@dataclass(frozen=True, slots=True)
class StageResult(Generic[T]):
    """Result of one heterogeneous stage with explicit terminal semantics."""

    status: StageStatus
    value: Optional[T] = None
    error: Optional[PipelineError] = None
    reason: Optional[str] = None
    stage: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status == "success":
            if self.error is not None:
                raise ValueError("success result cannot carry an error")
        elif self.value is not None:
            raise ValueError("only success results may carry a value")
        elif self.status == "skipped":
            if not self.reason:
                raise ValueError("skipped result requires a reason")
        elif self.error is None and not self.reason:
            raise ValueError("terminal non-success result requires error or reason")
        object.__setattr__(self, "metadata", _deep_freeze(dict(self.metadata)))

    @classmethod
    def success(cls, value: Optional[T] = None, *, stage: Optional[str] = None,
                metadata: Optional[Mapping[str, Any]] = None) -> "StageResult[T]":
        return cls("success", value=value, stage=stage, metadata=metadata or {})

    @classmethod
    def skipped(cls, reason: str, *, stage: Optional[str] = None) -> "StageResult[T]":
        return cls("skipped", reason=reason, stage=stage)

    @classmethod
    def rejected(cls, reason: str, *, stage: Optional[str] = None,
                 error: Optional[PipelineError] = None) -> "StageResult[T]":
        return cls("rejected", reason=reason, error=error, stage=stage)

    @classmethod
    def failed(cls, error: Optional[PipelineError] = None, *, reason: Optional[str] = None,
               stage: Optional[str] = None) -> "StageResult[T]":
        return cls("failed", error=error, reason=reason, stage=stage)

    @classmethod
    def timed_out(cls, reason: str = "stage timed out", *, stage: Optional[str] = None,
                  error: Optional[PipelineError] = None) -> "StageResult[T]":
        return cls("timed_out", reason=reason, error=error, stage=stage)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": self.status,
            "stage": self.stage,
            "reason": self.reason,
            "metadata": _deep_thaw(self.metadata),
        }
        if self.value is not None and self.status == "success":
            result["value"] = self.value
        if self.error is not None:
            result["error"] = self.error.to_dict()
        return result


__all__ = [
    "DatabaseContext",
    "PipelineError",
    "PipelineOutput",
    "QueryInput",
    "RetrievedContext",
    "ReplanningState",
    "SqlCandidate",
    "StageResult",
    "StageStatus",
    "TableContext",
]
