"""Verified SQL example memory (P1-D).

This module is deliberately independent from :mod:`memory_tool`.  The latter
stores conversational/query history and may contain failed attempts; this
module is an allow-listed few-shot example store.  It therefore fails closed:
an example must be explicitly verified (or originate from an explicitly
allowed calibration/training partition), must have executed successfully, and
must belong to the current schema fingerprint before it can be returned to a
prompt.

Only the in-process store is implemented here.  ``ValidatedExampleStore`` is a
small async port so a later Chroma/SQL implementation can be added without
changing the policy or the pipeline boundary.  No external persistence is
implied by this implementation.
"""
# Immutable Pydantic contracts intentionally repeat their local model config.
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ReviewStatus = Literal[
    "user_confirmed",
    "human_reviewed",
    "auto_success",
    "unreviewed",
    "rejected",
]

Partition = Literal[
    "training",
    "calibration",
    "production",
    "dev",
    "test",
    "held_out",
    "bird_gold",
    "gold",
    "unknown",
]

_ALLOWED_REVIEW = frozenset({"user_confirmed", "human_reviewed"})
_ALLOWED_PARTITIONS = frozenset({"training", "calibration"})
_FORBIDDEN_PARTITIONS = frozenset({"held_out", "bird_gold", "gold", "test"})
_FORBIDDEN_SOURCE_MARKERS = (
    "ground_truth",
    "ground-truth",
    "bird_gold",
    "bird-gold",
    "held_out",
    "held-out",
    "gold",
)

_SECRET_RE = re.compile(
    r"(?i)(password|passwd|api[_-]?key|token|secret|authorization|credential)"
    r"\s*([:=])\s*(['\"]?)[^\s,;)'\"]+\3",
)
_URL_RE = re.compile(r"(?i)\bhttps?://[^\s'\";,)]*")
_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_LONG_TOKEN_RE = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")
_SQL_COMMENT_RE = re.compile(r"(?s)(?:/\*.*?\*/|--[^\r\n]*|#[^\r\n]*)")
_WHITESPACE_RE = re.compile(r"\s+")
_QUESTION_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _bounded_text(value: Any, limit: int) -> str:
    """Return bounded text with common credentials and PII removed."""

    text = str(value or "")
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}={match.group(3)}[REDACTED]", text)
    text = _URL_RE.sub("[REDACTED_URL]", text)
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    return text[:limit]


def _redact_sql(value: Any, limit: int = 10_000) -> str:
    """Create a bounded, illustrative SQL template for prompt consumption.

    SQL stored by this module is never executed.  Obvious credentials,
    URLs, e-mail addresses and long bearer-like tokens are replaced while
    normal short literals remain available as useful examples.
    """

    sql = _SQL_COMMENT_RE.sub(" ", str(value or ""))
    sql = _SECRET_RE.sub(lambda match: f"{match.group(1)}={match.group(3)}[REDACTED]", sql)
    sql = _URL_RE.sub("'[REDACTED_URL]'", sql)
    sql = _EMAIL_RE.sub("'[REDACTED_EMAIL]'", sql)
    sql = _LONG_TOKEN_RE.sub("[REDACTED_TOKEN]", sql)
    return _WHITESPACE_RE.sub(" ", sql).strip()[:limit]


def _safe_json_value(value: Any, *, depth: int = 0) -> Any:
    """Bound and redact arbitrary semantic-intent metadata."""

    if depth > 5:
        return "[REDACTED_DEPTH]"
    if isinstance(value, Mapping):
        return {
            _bounded_text(key, 128): _safe_json_value(item, depth=depth + 1)
            for key, item in list(value.items())[:64]
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_safe_json_value(item, depth=depth + 1) for item in list(value)[:64]]
    if isinstance(value, str):
        return _bounded_text(value, 768)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _bounded_text(value, 768)


def _intent_signature(value: Mapping[str, Any] | None) -> str:
    payload = _safe_json_value(value or {})
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stable_example_id(
    scope_id: str,
    schema_fingerprint: str,
    question_pattern: str,
    sql: str,
    version: str,
) -> str:
    payload = "\x00".join((scope_id, schema_fingerprint, question_pattern, sql, version))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def schema_fingerprint_from_tables(tables: Sequence[Any]) -> str:
    """Build a stable shape fingerprint from legacy or V2 table rows.

    The helper intentionally includes names and column names only; descriptions
    and row data do not affect schema identity and are not retained in the
    validated-memory lifecycle metadata.
    """

    shape: list[tuple[str, tuple[str, ...]]] = []
    for row in tables or ():
        table_name = ""
        columns: Any = ()
        if isinstance(row, Mapping):
            table_name = str(
                row.get("table_name", row.get("name", row.get("table", ""))) or "",
            )
            columns = row.get("columns", row.get("column_descriptions", ()))
        elif isinstance(row, (list, tuple)):
            if row:
                table_name = str(row[0] or "")
            if len(row) > 3:
                columns = row[3] or ()
        else:
            table_name = str(
                getattr(row, "table_name", getattr(row, "name", "")) or "",
            )
            columns = getattr(row, "columns", ())
        column_names: list[str] = []
        for column in columns or ():
            if isinstance(column, Mapping):
                name = column.get("columnName", column.get("name", column.get("column", "")))
            else:
                name = getattr(column, "name", column)
            if name:
                column_names.append(str(name))
        if table_name:
            shape.append((table_name, tuple(sorted(set(column_names)))))
    payload = json.dumps(sorted(shape), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class ValidatedMemoryPolicyError(ValueError):
    """Raised when a candidate violates the verified-memory admission policy."""


class ValidatedExample(BaseModel):
    """A bounded, auditable SQL example suitable for verified memory."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )

    example_id: str | None = Field(default=None, max_length=128)
    scope_id: str = Field(min_length=1, max_length=256)
    schema_fingerprint: str = Field(min_length=1, max_length=128)
    question_pattern: str = Field(min_length=1, max_length=768)
    semantic_intent: Mapping[str, Any] = Field(default_factory=dict)
    sql: str = Field(min_length=1, max_length=10_000)
    source: str = Field(min_length=1, max_length=256)
    partition: Partition = "unknown"
    review_status: ReviewStatus = "unreviewed"
    version: str = Field(default="validated-example-v1", min_length=1, max_length=64)
    execution_succeeded: bool = False
    healer_output: bool = False
    stale: bool = False
    created_at: int = Field(default_factory=lambda: int(time.time()), ge=0)

    @field_validator("scope_id", "schema_fingerprint", "question_pattern", "source", "version")
    @classmethod
    def _validate_text(cls, value: str) -> str:
        return _bounded_text(value, 768).strip()

    @field_validator("question_pattern")
    @classmethod
    def _non_empty_pattern(cls, value: str) -> str:
        if not value:
            raise ValueError("question_pattern must not be empty")
        return value

    @field_validator("sql")
    @classmethod
    def _sanitize_sql(cls, value: str) -> str:
        sanitized = _redact_sql(value)
        if not sanitized:
            raise ValueError("sql must not be empty")
        return sanitized

    @field_validator("semantic_intent", mode="before")
    @classmethod
    def _sanitize_intent(cls, value: Any) -> Mapping[str, Any]:
        if value is None:
            return {}
        if hasattr(value, "model_dump"):
            value = value.model_dump()
        if not isinstance(value, Mapping):
            raise ValueError("semantic_intent must be a mapping")
        return _safe_json_value(value)

    @model_validator(mode="after")
    def _normalize_id_and_validate(self) -> "ValidatedExample":
        example_id = self.example_id or _stable_example_id(
            self.scope_id,
            self.schema_fingerprint,
            self.question_pattern,
            self.sql,
            self.version,
        )
        object.__setattr__(self, "example_id", example_id)
        # Admission checks are repeated by the store so a custom store cannot
        # accidentally bypass the policy by constructing a raw mapping.
        if self.partition in _FORBIDDEN_PARTITIONS:
            raise ValidatedMemoryPolicyError(
                f"partition {self.partition!r} is not allowed in validated memory",
            )
        source_text = str(self.source).lower()
        if any(marker in source_text for marker in _FORBIDDEN_SOURCE_MARKERS):
            raise ValidatedMemoryPolicyError("gold/held-out source is not allowed")
        if not self.execution_succeeded:
            raise ValidatedMemoryPolicyError("only successfully executed SQL may be stored")
        if self.healer_output and self.review_status not in _ALLOWED_REVIEW:
            raise ValidatedMemoryPolicyError("unreviewed Healer output is not allowed")
        if (
            self.review_status not in _ALLOWED_REVIEW
            and self.partition not in _ALLOWED_PARTITIONS
        ):
            raise ValidatedMemoryPolicyError(
                "example requires user/human review or training/calibration partition",
            )
        return self

    @property
    def verified(self) -> bool:
        """Whether the record satisfies the positive recall admission policy."""

        return (
            not self.stale
            and self.execution_succeeded
            and not self.healer_output
            or (
                not self.stale
                and self.execution_succeeded
                and self.healer_output
                and self.review_status in _ALLOWED_REVIEW
            )
        )

    def for_prompt(self) -> dict[str, Any]:
        """Return only bounded/redacted fields exposed to Analysis."""

        return {
            "example_id": self.example_id,
            "question_pattern": _bounded_text(self.question_pattern, 512),
            "semantic_intent": _safe_json_value(self.semantic_intent),
            "sql": _redact_sql(self.sql, 4_000),
            "source": _bounded_text(self.source, 128),
            "partition": self.partition,
            "review_status": self.review_status,
            "version": self.version,
        }


class ValidatedExampleStore(Protocol):
    """Async storage port for verified examples."""

    async def put(self, example: ValidatedExample) -> bool:
        """Insert or replace an admitted example."""

    async def recall(
        self,
        *,
        scope_id: str,
        schema_fingerprint: str,
        question_pattern: str,
        semantic_intent: Mapping[str, Any] | None = None,
        limit: int = 3,
    ) -> tuple[ValidatedExample, ...]:
        """Return only current, bounded, verified examples."""

    async def mark_schema_stale(self, scope_id: str, schema_fingerprint: str) -> int:
        """Mark old examples stale after a schema version change."""


@dataclass(slots=True)
class _StoredExample:
    example: ValidatedExample


class InMemoryValidatedExampleStore:
    """Deterministic in-process implementation of ``ValidatedExampleStore``.

    The store is intentionally not advertised as durable.  It is useful for
    tests, a single-process calibration run, and as a safe adapter seam for a
    future external store.  Schema changes are synchronized explicitly by
    ``mark_schema_stale`` and also enforced on every recall.
    """

    def __init__(self, *, max_examples: int = 3, max_context_chars: int = 8_000):
        if max_examples <= 0 or max_context_chars <= 0:
            raise ValueError("validated memory limits must be positive")
        self.max_examples = max_examples
        self.max_context_chars = max_context_chars
        self._records: dict[str, _StoredExample] = {}
        self._current_fingerprints: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def mark_schema_stale(self, scope_id: str, schema_fingerprint: str) -> int:
        """Record the current schema and stale all prior versions in scope."""

        if not scope_id or not schema_fingerprint:
            return 0
        async with self._lock:
            self._current_fingerprints[scope_id] = schema_fingerprint
            marked = 0
            for key, stored in list(self._records.items()):
                example = stored.example
                if (
                    example.scope_id == scope_id
                    and example.schema_fingerprint != schema_fingerprint
                    and not example.stale
                ):
                    self._records[key] = _StoredExample(example=example.model_copy(update={"stale": True}))
                    marked += 1
            return marked

    async def put(self, example: ValidatedExample) -> bool:
        """Admit one example after rechecking all safety rules."""

        # Revalidate through Pydantic to support adapters passing equivalent
        # model subclasses while keeping this method fail closed.
        candidate = example if isinstance(example, ValidatedExample) else ValidatedExample.model_validate(example)
        if not candidate.verified:
            # A stale candidate is valid historical data but not admissible as
            # a new record; no silent resurrection is allowed.
            return False
        await self.mark_schema_stale(candidate.scope_id, candidate.schema_fingerprint)
        async with self._lock:
            self._records[candidate.example_id] = _StoredExample(candidate)
        return True

    @staticmethod
    def _score(example: ValidatedExample, query_tokens: set[str], intent: str) -> float:
        tokens = set(_QUESTION_TOKEN_RE.findall(example.question_pattern.lower()))
        overlap = len(tokens & query_tokens) / max(1, len(tokens | query_tokens))
        intent_score = 0.25 if intent and _intent_signature(example.semantic_intent) == intent else 0.0
        review_score = 0.1 if example.review_status == "human_reviewed" else 0.05
        return overlap + intent_score + review_score

    async def recall(
        self,
        *,
        scope_id: str,
        schema_fingerprint: str,
        question_pattern: str,
        semantic_intent: Mapping[str, Any] | None = None,
        limit: int = 3,
    ) -> tuple[ValidatedExample, ...]:
        """Recall same-schema examples using deterministic lexical ranking."""

        if not scope_id or not schema_fingerprint or limit <= 0:
            return ()
        bounded_limit = min(int(limit), self.max_examples)
        query_tokens = set(_QUESTION_TOKEN_RE.findall(_bounded_text(question_pattern, 768).lower()))
        intent = _intent_signature(semantic_intent)
        # Synchronize lifecycle before selecting candidates.  This makes a
        # schema transition observable as ``stale=True`` even when no new
        # example is inserted after the transition.
        await self.mark_schema_stale(scope_id, schema_fingerprint)
        async with self._lock:
            candidates = []
            for stored in self._records.values():
                example = stored.example
                if (
                    example.scope_id != scope_id
                    or example.schema_fingerprint != schema_fingerprint
                    or example.stale
                    or not example.verified
                ):
                    continue
                candidates.append((self._score(example, query_tokens, intent), example))
            candidates.sort(key=lambda item: (-item[0], item[1].example_id or ""))
            return tuple(item[1] for item in candidates[:bounded_limit])

    async def clear(self) -> None:
        """Clear the process-local store; intended for tests/calibration runs."""

        async with self._lock:
            self._records.clear()
            self._current_fingerprints.clear()


class ValidatedExampleMemory:
    """Policy-aware facade used by the Pipeline V2 memory boundary."""

    def __init__(
        self,
        store: ValidatedExampleStore,
        *,
        enabled: bool = False,
        max_examples: int = 3,
        max_context_chars: int = 8_000,
    ):
        if max_examples <= 0 or max_context_chars <= 0:
            raise ValueError("validated memory limits must be positive")
        self.store = store
        self.enabled = bool(enabled)
        self.max_examples = max_examples
        self.max_context_chars = max_context_chars

    async def add(self, example: ValidatedExample | Mapping[str, Any]) -> bool:
        """Add only an admitted record; disabled memory performs no write."""

        if not self.enabled:
            return False
        candidate = example if isinstance(example, ValidatedExample) else ValidatedExample.model_validate(example)
        return await self.store.put(candidate)

    async def recall(
        self,
        *,
        scope_id: str,
        schema_fingerprint: str,
        question_pattern: str,
        semantic_intent: Mapping[str, Any] | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """Return safe prompt records only when the feature is enabled."""

        if not self.enabled:
            return ()
        records = await self.store.recall(
            scope_id=scope_id,
            schema_fingerprint=schema_fingerprint,
            question_pattern=question_pattern,
            semantic_intent=semantic_intent,
            limit=min(limit or self.max_examples, self.max_examples),
        )
        return tuple(record.for_prompt() for record in records if record.verified)

    def render_prompt(self, records: Sequence[Mapping[str, Any]]) -> str:
        """Render a bounded, source-labelled few-shot block for Analysis."""

        if not self.enabled or not records:
            return ""
        sections: list[str] = [
            "VERIFIED SQL EXAMPLES (illustrative only; follow current schema):",
        ]
        for index, record in enumerate(records[: self.max_examples], 1):
            semantic = json.dumps(
                _safe_json_value(record.get("semantic_intent", {})),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            section = (
                f"Example {index}\n"
                f"Question pattern: {_bounded_text(record.get('question_pattern'), 512)}\n"
                f"Semantic intent: {semantic[:1_500]}\n"
                f"SQL template: {_redact_sql(record.get('sql'), 4_000)}\n"
            )
            prospective = "\n".join(sections + [section])
            if len(prospective) > self.max_context_chars:
                break
            sections.append(section)
        return "\n".join(sections)[: self.max_context_chars]


__all__ = [
    "InMemoryValidatedExampleStore",
    "Partition",
    "ReviewStatus",
    "ValidatedExample",
    "ValidatedExampleMemory",
    "ValidatedExampleStore",
    "ValidatedMemoryPolicyError",
    "schema_fingerprint_from_tables",
]
