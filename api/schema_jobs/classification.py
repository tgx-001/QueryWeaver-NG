"""Stable schema sync failure classification without message inspection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional

from .models import FailureCategory


@dataclass(frozen=True, slots=True)
class FailureClassification:
    """Classification metadata derived only from stable codes/types."""

    category: FailureCategory
    retryable: bool
    code: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "retryable": self.retryable,
            "code": self.code,
        }


_TRANSIENT_CODES = frozenset({
    "timeout", "query_timeout", "schema_timeout", "schema_refresh_timeout",
    "connection_resolve_failed", "service_unavailable", "backend_unavailable",
    "temporary_unavailable", "rate_limited", "transient", "network_error",
})
_SOURCE_AUTH_CODES = frozenset({
    "source_auth", "authentication_failed", "connection_auth_failed",
    "permission_denied", "unauthorized", "forbidden",
})
_SOURCE_SCHEMA_CODES = frozenset({
    "source_schema", "schema_not_found", "object_not_found", "unsupported_schema",
    "schema_invalid_result", "source_schema_error", "source_hash_changed",
})
_INVALID_CONFIG_CODES = frozenset({
    "invalid_config", "invalid_connection_url", "unsupported_database_url",
    "unsupported_dialect", "invalid_timeout", "invalid_mode", "invalid_graph_id",
    "invalid_stage_callable",
})
_PERMANENT_CODES = frozenset({
    "permanent_data", "invalid_query_result", "serialization_error", "constraint_error",
    "invalid_upsert_payload", "graph_scope_violation", "prepared_payload_missing",
})
_PARTIAL_CODES = frozenset({"partial_commit", "commit_partial", "commit_inconsistent"})


def _stable_error_code(error: Optional[BaseException], code: Optional[str]) -> Optional[str]:
    candidate = code if code is not None else getattr(error, "code", None)
    if not isinstance(candidate, str) or not candidate.strip():
        return None
    return candidate.strip().lower()[:128]


class FailureClassifier:
    """Classify errors using stable error codes, retryable flags and types only."""

    def classify_detail(  # pylint: disable=too-many-return-statements
        self,
        error: Optional[BaseException] = None,
        *,
        code: Optional[str] = None,
        retryable: Optional[bool] = None,
    ) -> FailureClassification:
        stable_code = _stable_error_code(error, code)
        if retryable is None:
            candidate = getattr(error, "retryable", None)
            retryable = candidate if isinstance(candidate, bool) else None

        if stable_code in _PARTIAL_CODES:
            return FailureClassification("partial_commit", False, stable_code)
        if stable_code in _SOURCE_AUTH_CODES:
            return FailureClassification("source_auth", False, stable_code)
        if stable_code in _SOURCE_SCHEMA_CODES:
            return FailureClassification("source_schema", False, stable_code)
        if stable_code in _INVALID_CONFIG_CODES:
            return FailureClassification("invalid_config", False, stable_code)
        if stable_code in _PERMANENT_CODES:
            return FailureClassification("permanent_data", False, stable_code)
        if stable_code in _TRANSIENT_CODES:
            return FailureClassification("transient", True, stable_code)
        if retryable is True:
            return FailureClassification("transient", True, stable_code)

        if isinstance(error, PermissionError):
            return FailureClassification("source_auth", False, stable_code)
        if isinstance(error, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
            return FailureClassification("transient", True, stable_code)
        if isinstance(error, ValueError):
            return FailureClassification("invalid_config", False, stable_code)
        return FailureClassification("permanent_data", False, stable_code)

    def classify(
        self,
        error: Optional[BaseException] = None,
        *,
        code: Optional[str] = None,
        retryable: Optional[bool] = None,
    ) -> FailureCategory:
        """Return just the stable category for simple callers."""

        return self.classify_detail(error, code=code, retryable=retryable).category

    def is_transient(
        self,
        error: Optional[BaseException] = None,
        *,
        code: Optional[str] = None,
        retryable: Optional[bool] = None,
    ) -> bool:
        return self.classify(error, code=code, retryable=retryable) == "transient"


__all__ = ["FailureClassification", "FailureClassifier"]
