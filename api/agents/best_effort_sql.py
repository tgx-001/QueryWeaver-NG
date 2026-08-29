"""Bounded read-only SQL fallback used after Analysis contract failures.

The fallback is intentionally small and opt-in.  It is not a second general
Text2SQL planner: it receives the already retrieved schema, asks for one
read-only statement under a separate two-call format/transport budget, and
fails closed when the response is not a single validated query.  The caller
may inspect a deterministic schema probe as a diagnostic, but that probe is
never an answer and must not be executed by the pipeline.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

import sqlglot
from sqlglot import expressions as exp
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from api.sql_utils import DatabaseSpecificQuoter, SQLIdentifierQuoter
from api.model_errors import (
    ModelServiceError,
    ModelTimeoutError,
    classify_model_error,
)

from .utils import (
    ResponseParseError,
    is_retryable_model_error,
    parse_json_object_strict,
    retry_policy_for_role,
    run_completion,
    sleep_for_retry,
)


_FENCED_RE = re.compile(
    r"\A\s*```(?P<language>[A-Za-z0-9_-]*)\s*\n?(?P<body>.*?)\n?```\s*\Z",
    re.IGNORECASE | re.DOTALL,
)
_WRITE_ROOTS = (
    exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter,
    exp.Merge, exp.TruncateTable, exp.Command,
)
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_DIALECTS = {
    "postgresql": "postgres",
    "postgres": "postgres",
    "mariadb": "mysql",
}
_WRITE_WORDS = re.compile(
    r"(?i)\b(?:insert|update|delete|replace|merge|upsert|create|alter|drop|truncate)\b"
    r"|新增|添加|写入|插入|更新|修改|删除|移除|创建|变更|清空|重命名"
)


class BestEffortSqlRequest(BaseModel):
    """Bounded fallback input; schema text is already selected and budgeted."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=2_048)
    instructions: str = Field(default="", max_length=2_000)
    schema_text: str = Field(min_length=1, max_length=16_000)
    dialect: str = Field(default="mysql", min_length=1, max_length=32)
    failure_summary: str = Field(default="", max_length=2_000)
    known_tables: tuple[str, ...] = Field(default=(), max_length=128)
    known_columns: tuple[str, ...] = Field(default=(), max_length=512)


class BestEffortSqlResponse(BaseModel):
    """Strict native structured-output contract for the fallback call."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    sql_query: str = Field(min_length=1, max_length=16_000)


class BestEffortSqlError(ResponseParseError):
    """SQL-free diagnostics for a failed optional fallback call."""

    def __init__(
        self,
        message: str = "best-effort SQL fallback failed",
        *,
        reason: Optional[str] = None,
        cause_type: str = "format_error",
        provider_code: Optional[str] = None,
        status_code: Optional[int] = None,
        retryable: bool = False,
        attempts: int = 0,
    ) -> None:
        self.cause_type = _bounded(cause_type, 64) or "fallback_error"
        self.provider_code = _bounded(provider_code, 128) or None
        self.status_code = status_code if isinstance(status_code, int) else None
        self.retryable = bool(retryable)
        self.attempts = max(0, int(attempts or 0))
        self.reason = _bounded(reason or message, 256) or "best-effort SQL fallback failed"
        super().__init__(self.reason)


@dataclass(frozen=True, slots=True)
class BestEffortSqlResult:
    """A validated model fallback candidate and safe provenance."""

    sql_query: str
    method: str
    attempts: int
    deterministic_probe: bool = False


def _bounded(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _dialect(value: Optional[str]) -> str:
    normalized = str(value or "mysql").strip().lower()
    return _DIALECTS.get(normalized, normalized or "mysql")


def read_only_question_allowed(question: Any) -> bool:
    """Return false for an explicit write/DDL request.

    This is intentionally conservative.  A request that contains a write
    verb is never converted into a SELECT probe merely because Analysis
    failed; off-topic requests are rejected upstream by Relevancy.
    """

    return not bool(_WRITE_WORDS.search(str(question or "")))


def schema_text_from_rows(rows: Sequence[Any], *, limit: int = 16_000) -> str:
    """Serialize only bounded schema rows for the fallback prompt."""

    safe_rows: list[Any] = []
    for row in rows or ():
        if not isinstance(row, (list, tuple)) or not row:
            continue
        name = _bounded(row[0], 256)
        if not name:
            continue
        columns = []
        for column in (row[3] if len(row) > 3 else []) or ():
            if not isinstance(column, Mapping) or not column.get("columnName"):
                continue
            columns.append({
                "columnName": _bounded(column.get("columnName"), 256),
                "dataType": _bounded(column.get("dataType"), 96),
                "keyType": _bounded(column.get("keyType"), 64),
                "description": _bounded(column.get("description"), 256),
            })
        safe_rows.append([
            name,
            _bounded(row[1] if len(row) > 1 else "", 512),
            _bounded(row[2] if len(row) > 2 else "", 768),
            columns[:256],
        ])
    text = json.dumps(safe_rows, ensure_ascii=False, separators=(",", ":"))
    return text[:limit]


def _known_table_names(rows: Sequence[Any]) -> tuple[str, ...]:
    return tuple(
        _bounded(row[0], 256)
        for row in rows or ()
        if isinstance(row, (list, tuple)) and row and row[0]
    )


def has_real_schema(rows: Sequence[Any]) -> bool:
    """Return whether at least one selected table has a real column name."""

    return any(
        isinstance(row, (list, tuple)) and len(row) > 3 and any(
            isinstance(column, Mapping) and str(column.get("columnName") or "").strip()
            for column in (row[3] or ())
        )
        for row in rows or ()
    )


def known_table_names(rows: Sequence[Any]) -> tuple[str, ...]:
    """Return bounded table names for SQL validation and fallback prompts."""

    return _known_table_names(rows)


def known_column_names(rows: Sequence[Any]) -> tuple[str, ...]:
    """Return bounded, case-preserving names for SQL column validation."""

    names: list[str] = []
    seen: set[str] = set()
    for row in rows or ():
        if not isinstance(row, (list, tuple)) or len(row) <= 3:
            continue
        for column in (row[3] or ()):
            if not isinstance(column, Mapping):
                continue
            name = _bounded(column.get("columnName"), 256).strip()
            folded = name.casefold()
            if name and folded not in seen:
                seen.add(folded)
                names.append(name)
    return tuple(names[:512])


def fallback_analysis_result(
    result: BestEffortSqlResult,
    rows: Sequence[Any],
    *,
    reason: str,
) -> dict[str, Any]:
    """Build the common Analysis-shaped answer consumed by both pipelines."""

    tables = [
        _bounded(row[0], 256)
        for row in rows or ()
        if isinstance(row, (list, tuple)) and row and row[0]
    ]
    return {
        "is_sql_translatable": True,
        "query_analysis": "Best-effort read-only SQL candidate after analysis recovery.",
        "explanation": "A bounded fallback candidate was generated from the selected schema.",
        "sql_query": result.sql_query,
        "tables_used": tables,
        "missing_information": [],
        "ambiguities": [],
        "table_descriptions": [],
        "column_descriptions": [],
        "instructions_comments": [f"analysis_fallback:{_bounded(reason, 64)}"],
        "confidence": 0.05,
    }


def _parse_single_read(
    sql: str,
    dialect: Optional[str],
    known_tables: Sequence[str] = (),
    known_columns: Sequence[str] = (),
) -> str:
    """Validate one read-only query and reject constant/fabricated probes."""

    candidate = str(sql or "").strip()
    if not candidate:
        raise ValueError("empty SQL")
    try:
        statements = [
            statement for statement in sqlglot.parse(candidate, read=_dialect(dialect))
            if statement is not None
        ]
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise ValueError("SQL parse failed") from exc
    if len(statements) != 1 or not isinstance(statements[0], _READ_ROOTS):
        raise ValueError("SQL must be one SELECT/CTE query")
    statement = statements[0]
    if any(statement.find(root) is not None for root in _WRITE_ROOTS):
        raise ValueError("read-only fallback cannot contain a write")

    tables = {
        str(table.name).casefold()
        for table in statement.find_all(exp.Table)
        if table.name
    }
    cte_names = {
        str(cte.alias).casefold()
        for cte in statement.find_all(exp.CTE)
        if cte.alias
    }
    known = {str(name).casefold() for name in known_tables if name}
    if not tables or (known and any(name not in known and name not in cte_names for name in tables)):
        raise ValueError("fallback SQL references a table outside the selected schema")

    known_column_set = {
        str(name).casefold() for name in known_columns if str(name).strip()
    }
    if known_column_set:
        referenced_columns = {
            str(column.name).casefold()
            for column in statement.find_all(exp.Column)
            if getattr(column, "name", None)
        }
        if any(name not in known_column_set for name in referenced_columns):
            raise ValueError("fallback SQL references a column outside the selected schema")

    projections = list(statement.expressions or ()) if isinstance(statement, exp.Select) else []
    has_column = statement.find(exp.Column) is not None
    has_aggregate = any(statement.find(kind) is not None for kind in (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max))
    if projections and all(isinstance(item, exp.Literal) for item in projections) and not has_column and not has_aggregate:
        raise ValueError("constant SELECT is not an acceptable fallback")
    return candidate


validate_read_only_sql = _parse_single_read


def _recover_response(
    response: str,
    dialect: str,
    known_tables: Sequence[str],
    known_columns: Sequence[str] = (),
) -> Optional[str]:
    """Recover only an exact JSON object or one fenced JSON/SQL block."""

    body = str(response or "").strip()
    if not body:
        return None
    match = _FENCED_RE.fullmatch(body)
    if match:
        language = match.group("language").strip().lower()
        inner = match.group("body").strip()
        if language in {"json", ""} and inner.startswith("{"):
            try:
                parsed = BestEffortSqlResponse.model_validate(json.loads(inner))
                return _parse_single_read(
                    parsed.sql_query, dialect, known_tables, known_columns,
                )
            except (json.JSONDecodeError, ValidationError, ValueError, TypeError):
                return None
        if language in {"sql", "mysql", "postgres", "postgresql", ""}:
            try:
                return _parse_single_read(inner, dialect, known_tables, known_columns)
            except ValueError:
                return None
        return None
    if body.startswith("{") and body.endswith("}"):
        try:
            parsed = BestEffortSqlResponse.model_validate(json.loads(body))
            return _parse_single_read(
                parsed.sql_query, dialect, known_tables, known_columns,
            )
        except (json.JSONDecodeError, ValidationError, ValueError, TypeError):
            return None
    return None


def deterministic_schema_probe(rows: Sequence[Any], dialect: Optional[str]) -> Optional[str]:
    """Build a real-table/real-column, low-confidence read-only probe."""

    for row in rows or ():
        if not isinstance(row, (list, tuple)) or not row or not row[0]:
            continue
        table = str(row[0]).strip()
        columns = [
            column for column in (row[3] if len(row) > 3 else []) or ()
            if isinstance(column, Mapping) and str(column.get("columnName") or "").strip()
        ]
        if not columns:
            continue
        primary = next(
            (column for column in columns
             if "PRIMARY" in str(column.get("keyType") or "").upper()),
            columns[0],
        )
        column = str(primary.get("columnName")).strip()
        quote = DatabaseSpecificQuoter.get_quote_char(str(dialect or "mysql"))
        table_sql = SQLIdentifierQuoter.quote_identifier(table, quote)
        column_sql = SQLIdentifierQuoter.quote_identifier(column, quote)
        candidate = f"SELECT {column_sql} FROM {table_sql} LIMIT 100"
        try:
            return _parse_single_read(candidate, dialect, (table,))
        except ValueError:
            continue
    return None


class BestEffortSqlGenerator:
    """Generate at most one bounded read-only fallback candidate."""

    def __init__(self, custom_api_key: Optional[str] = None, custom_model: Optional[str] = None):
        self.custom_api_key = custom_api_key
        self.custom_model = custom_model
        self.last_diagnostics: dict[str, Any] = {
            "cause_type": None, "provider_code": None, "status_code": None,
            "retryable": False, "attempts": 0, "reason": None,
        }

    @staticmethod
    def _request(value: BestEffortSqlRequest | Mapping[str, Any]) -> BestEffortSqlRequest:
        if isinstance(value, BestEffortSqlRequest):
            return value
        return BestEffortSqlRequest.model_validate(value)

    @staticmethod
    def _prompt(request: BestEffortSqlRequest) -> str:
        return (
            "You are a constrained read-only SQL fallback generator. Return exactly "
            "one JSON object with exactly one key, sql_query. The value must be one "
            "executable SELECT or WITH query, with no Markdown, comments, explanation, "
            "or additional keys. Use only the tables and columns in the supplied schema. "
            "Never return SELECT 1 or another constant-only query. Use the minimum "
            "requested projection; helper columns used only for filtering, ordering, "
            "joining, or aggregation must not be projected. Do not emit INSERT, UPDATE, "
            "DELETE, MERGE, CREATE, ALTER, DROP, or any other write/DDL. Keep the SQL "
            "short. Standard shape example: {\"sql_query\":\"SELECT id FROM orders "
            "LIMIT 100\"}.\n\n"
            "<question>\n" + request.question + "\n</question>\n"
            "<instructions>\n" + request.instructions + "\n</instructions>\n"
            "<dialect>\n" + request.dialect + "\n</dialect>\n"
            "<selected_schema_json>\n" + request.schema_text + "\n</selected_schema_json>\n"
            "<analysis_failure>\n" + request.failure_summary + "\n</analysis_failure>\n"
            "Return exactly {\"sql_query\":\"...\"}."
        )

    @staticmethod
    def _provider_diagnostics(error: ModelServiceError, *, attempts: int, retryable: bool) -> dict[str, Any]:
        return {
            "cause_type": type(error).__name__,
            "provider_code": getattr(error, "code", None),
            "status_code": getattr(error, "status_code", None),
            "retryable": bool(retryable),
            "attempts": attempts,
            "reason": "Best-effort SQL fallback provider request failed",
        }

    async def generate(self, request: BestEffortSqlRequest | Mapping[str, Any]) -> BestEffortSqlResult:
        normalized = self._request(request)
        configured = retry_policy_for_role("analysis_fallback")
        # This fallback deliberately has two model calls at most, even when
        # legacy global retry settings expose the old 1+3 policy.
        max_retries = min(1, configured.max_retries)
        backoff = configured.backoff_seconds[:max_retries] or ((1.0,) if max_retries else ())
        from .utils import RetryPolicy  # local import keeps old callers light
        policy = RetryPolicy(max_retries, backoff)
        messages: list[dict[str, str]] = [{"role": "user", "content": self._prompt(normalized)}]
        attempts = 0
        last_response = ""
        last_reason = "best_effort_sql_unavailable"
        for attempt in range(policy.total_attempts):
            attempts += 1
            try:
                response = await run_completion(
                    messages,
                    self.custom_model,
                    self.custom_api_key,
                    temperature=0,
                    max_tokens=1_024,
                    response_format=BestEffortSqlResponse,
                    application_retries=False,
                    retry_policy=policy,
                )
                last_response = response or ""
                try:
                    parsed = BestEffortSqlResponse.model_validate(
                        parse_json_object_strict(response, required_keys=("sql_query",))
                    )
                    sql = _parse_single_read(
                        parsed.sql_query,
                        normalized.dialect,
                        normalized.known_tables,
                        normalized.known_columns,
                    )
                    self.last_diagnostics = {
                        "cause_type": None, "provider_code": None, "status_code": None,
                        "retryable": False, "attempts": attempts, "reason": "ok",
                    }
                    return BestEffortSqlResult(sql, "model", attempts)
                except (ResponseParseError, ValidationError, ValueError, TypeError):
                    last_reason = "best_effort_sql_format_invalid"
            except asyncio.CancelledError:
                raise
            except (TimeoutError, asyncio.TimeoutError) as exc:
                error = ModelTimeoutError()
                retryable = attempt < policy.total_attempts - 1 and is_retryable_model_error(error)
                self.last_diagnostics = self._provider_diagnostics(error, attempts=attempts, retryable=retryable)
                last_reason = error.code
                if retryable:
                    messages.append({"role": "user", "content": self._retry_feedback("provider", error.code)})
                    await sleep_for_retry(policy, attempt + 1)
                    continue
                raise BestEffortSqlError(
                    "Best-effort SQL fallback provider request failed",
                    **self.last_diagnostics,
                ) from exc
            except ModelServiceError as exc:
                retryable = attempt < policy.total_attempts - 1 and is_retryable_model_error(exc)
                self.last_diagnostics = self._provider_diagnostics(exc, attempts=attempts, retryable=retryable)
                last_reason = exc.code
                if retryable:
                    messages.append({"role": "user", "content": self._retry_feedback("provider", exc.code)})
                    await sleep_for_retry(policy, attempt + 1)
                    continue
                raise BestEffortSqlError(
                    "Best-effort SQL fallback provider request failed",
                    **self.last_diagnostics,
                ) from exc
            except Exception as exc:  # mocked providers may raise raw errors
                error = classify_model_error(exc)
                retryable = attempt < policy.total_attempts - 1 and is_retryable_model_error(error)
                self.last_diagnostics = self._provider_diagnostics(error, attempts=attempts, retryable=retryable)
                last_reason = error.code
                if retryable:
                    messages.append({"role": "user", "content": self._retry_feedback("provider", error.code)})
                    await sleep_for_retry(policy, attempt + 1)
                    continue
                raise BestEffortSqlError(
                    "Best-effort SQL fallback provider request failed",
                    **self.last_diagnostics,
                ) from exc

            if attempt < policy.total_attempts - 1:
                messages.append({"role": "assistant", "content": last_response})
                messages.append({"role": "user", "content": self._retry_feedback("format", last_reason)})
                await sleep_for_retry(policy, attempt + 1)
                continue

        recovered = _recover_response(
            last_response,
            normalized.dialect,
            normalized.known_tables,
            normalized.known_columns,
        )
        if recovered:
            self.last_diagnostics = {
                "cause_type": None, "provider_code": None, "status_code": None,
                "retryable": False, "attempts": attempts, "reason": "recovered",
            }
            return BestEffortSqlResult(recovered, "recovered", attempts)
        self.last_diagnostics = {
            "cause_type": "format_error", "provider_code": "best_effort_sql_format_invalid",
            "status_code": None, "retryable": False, "attempts": attempts,
            "reason": "Best-effort SQL fallback response failed validation",
        }
        raise BestEffortSqlError(
            "Best-effort SQL fallback response failed validation",
            **self.last_diagnostics,
        )

    @staticmethod
    def _retry_feedback(kind: str, code: Optional[str]) -> str:
        if kind == "format":
            return (
                "The previous fallback response failed the read-only SQL contract "
                f"(code: {_bounded(code, 96) or 'best_effort_sql_format_invalid'}). "
                "Retry exactly once and return only {\"sql_query\":\"...\"}; the "
                "value must be one SELECT/WITH query using the selected schema, with "
                "no Markdown or explanation."
            )
        return (
            "The previous fallback request failed transiently "
            f"(code: {_bounded(code, 96) or 'model_unavailable'}). Retry once and "
            "return exactly {\"sql_query\":\"...\"}."
        )


__all__ = [
    "BestEffortSqlError", "BestEffortSqlGenerator", "BestEffortSqlRequest",
    "BestEffortSqlResponse", "BestEffortSqlResult", "deterministic_schema_probe",
    "fallback_analysis_result", "has_real_schema", "known_column_names", "known_table_names",
    "schema_text_from_rows", "read_only_question_allowed", "validate_read_only_sql",
]
