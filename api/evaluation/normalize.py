"""Deterministic, bounded result normalization and equivalence helpers.

The evaluation layer deliberately keeps a small preview and a stable digest.  A
caller can compare the bounded in-process sample without ever serializing an
unbounded query result.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
from collections import Counter
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence
from uuid import UUID

from pydantic import BaseModel, Field

from .models import SqlExecutionArtifact


PREVIEW_LIMIT = 50
COMPARISON_SAMPLE_LIMIT = 1000


class EquivalenceResult(BaseModel):
    """Explainable result of deterministic artifact comparison."""

    equivalent: bool
    reason: str
    actual_columns: list[str] = Field(default_factory=list)
    expected_columns: list[str] = Field(default_factory=list)
    actual_row_count: int = 0
    expected_row_count: int = 0
    compared_rows: int = 0
    used_hash: bool = False


def normalize_value(value: Any) -> Any:  # pylint: disable=too-many-return-statements,too-many-branches
    """Convert common database values to stable JSON-compatible values.

    Type tags avoid collisions such as ``NULL`` versus an empty string and
    preserve the distinction between a date and a string that happens to look
    like a date.
    """

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, Decimal):
        return {"__type__": "decimal", "value": format(value, "f")}
    if isinstance(value, float):
        if math.isnan(value):
            return {"__type__": "float", "value": "nan"}
        if math.isinf(value):
            return {"__type__": "float", "value": "-inf" if value < 0 else "inf"}
        return value
    if isinstance(value, datetime):
        normalized = value
        if normalized.tzinfo is not None:
            normalized = normalized.astimezone(timezone.utc)
        return {"__type__": "datetime", "value": normalized.isoformat()}
    if isinstance(value, date):
        return {"__type__": "date", "value": value.isoformat()}
    if isinstance(value, time):
        normalized = value
        if normalized.tzinfo is not None:
            # A time cannot be converted to UTC without a date.  Preserve the
            # offset in ISO format, which is deterministic and lossless.
            return {"__type__": "time", "value": normalized.isoformat()}
        return {"__type__": "time", "value": normalized.isoformat()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        encoded = base64.b64encode(bytes(value)).decode("ascii")
        return {"__type__": "bytes", "value": encoded}
    if isinstance(value, UUID):
        return {"__type__": "uuid", "value": str(value)}
    if isinstance(value, Mapping):
        return {str(key): normalize_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        # Sets are not ordered by definition; stable sorting is only for this
        # JSON conversion and does not affect SQL row comparison semantics.
        items = [normalize_value(item) for item in value]
        if isinstance(value, (set, frozenset)):
            items.sort(key=_canonical_json)
        return items
    return str(value)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _normalize_row(row: Any, columns: Sequence[str] | None = None) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return {str(key): normalize_value(value) for key, value in row.items()}
    values = list(row) if isinstance(row, (list, tuple)) else [row]
    names = list(columns or [f"column_{index}" for index in range(len(values))])
    return {
        names[index] if index < len(names) else f"column_{index}": normalize_value(value)
        for index, value in enumerate(values)
    }


def _row_digest(row: Mapping[str, Any]) -> bytes:
    return hashlib.sha256(_canonical_json(row).encode("utf-8")).digest()


def artifact_from_rows(  # pylint: disable=too-many-arguments,too-many-locals
    sql: str | None,
    rows: Iterable[Any],
    *,
    database_id: str | None = None,
    dialect: str | None = None,
    columns: Sequence[str] | None = None,
    truncated: bool = False,
    execution_time_ms: float = 0.0,
    read_only: bool = True,
    preview_limit: int = PREVIEW_LIMIT,
    comparison_limit: int = COMPARISON_SAMPLE_LIMIT,
) -> SqlExecutionArtifact:
    """Build a bounded artifact from an iterable of database rows."""

    normalized_columns = list(columns or [])
    preview: list[dict[str, Any]] = []
    comparison_rows: list[dict[str, Any]] = []
    ordered_digest = hashlib.sha256()
    unordered_xor = 0
    unordered_sum = 0
    row_count = 0
    for raw_row in rows:
        row = _normalize_row(raw_row, normalized_columns or None)
        if not normalized_columns:
            normalized_columns = list(row.keys())
        row_count += 1
        digest = _row_digest(row)
        ordered_digest.update(digest)
        digest_int = int.from_bytes(digest, "big")
        unordered_xor ^= digest_int
        unordered_sum = (unordered_sum + digest_int) % (1 << 256)
        if len(preview) < max(0, preview_limit):
            preview.append(row)
        if len(comparison_rows) < max(0, comparison_limit):
            comparison_rows.append(row)

    header = _canonical_json({"columns": normalized_columns, "rows": row_count})
    # The unordered components preserve duplicates (sum) while avoiding an
    # unbounded collection of rows.  The ordered digest is useful for the
    # default order-sensitive path.
    ordered_result_hash = hashlib.sha256(
        f"{header}|ordered={ordered_digest.hexdigest()}".encode("utf-8")
    ).hexdigest()
    unordered_result_hash = hashlib.sha256(
        f"{header}|xor={unordered_xor:x}|sum={unordered_sum:x}".encode("utf-8")
    ).hexdigest()
    # ``result_hash`` remains the historical/order-sensitive alias.  New
    # callers should select one of the explicit hashes for large results.
    result_hash = ordered_result_hash
    artifact = SqlExecutionArtifact(
        sql=sql,
        database_id=database_id,
        dialect=dialect,
        columns=normalized_columns,
        preview_rows=preview,
        row_count=row_count,
        result_hash=result_hash,
        ordered_result_hash=ordered_result_hash,
        unordered_result_hash=unordered_result_hash,
        truncated=bool(truncated),
        execution_time_ms=max(0.0, float(execution_time_ms)),
        read_only=read_only,
    )
    return artifact.attach_comparison_rows(comparison_rows)


def artifact_error(  # pylint: disable=too-many-arguments
    sql: str | None,
    error_code: str,
    error_message: str | None = None,
    *,
    database_id: str | None = None,
    dialect: str | None = None,
    read_only: bool = True,
) -> SqlExecutionArtifact:
    """Create a bounded failed execution artifact."""

    return SqlExecutionArtifact(
        sql=sql,
        database_id=database_id,
        dialect=dialect,
        error_code=error_code,
        error_message=error_message,
        read_only=read_only,
    )


def _numeric_value(value: Any) -> Decimal | float | int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return value
    if isinstance(value, dict) and value.get("__type__") == "decimal":
        try:
            return Decimal(str(value.get("value")))
        except Exception:  # pylint: disable=broad-exception-caught
            return None
    return None


def _values_equal(left: Any, right: Any, tolerance: float) -> bool:  # pylint: disable=too-many-return-statements
    if left is None or right is None:
        return left is None and right is None
    left_number = _numeric_value(left)
    right_number = _numeric_value(right)
    if left_number is not None and right_number is not None:
        try:
            return abs(float(left_number) - float(right_number)) <= tolerance
        except (OverflowError, ValueError):
            return left_number == right_number
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        if set(left) != set(right):
            return False
        return all(_values_equal(left[key], right[key], tolerance) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _values_equal(item_left, item_right, tolerance)
            for item_left, item_right in zip(left, right)
        )
    return type(left) is type(right) and left == right


def _rows_equal(left: Mapping[str, Any], right: Mapping[str, Any], tolerance: float) -> bool:
    if list(left.keys()) != list(right.keys()):
        return False
    return all(_values_equal(left[key], right[key], tolerance) for key in left)


def compare_artifacts(
    actual: SqlExecutionArtifact,
    expected: SqlExecutionArtifact,
    *,
    order_sensitive: bool = False,
    column_order_sensitive: bool = True,
    numeric_tolerance: float = 1e-6,
) -> EquivalenceResult:
    """Compare two bounded artifacts while retaining SQL result semantics."""

    if actual.error_code or expected.error_code:
        equivalent = actual.error_code == expected.error_code and not (
            actual.error_code is None or expected.error_code is None
        )
        return EquivalenceResult(
            equivalent=equivalent,
            reason="same_error" if equivalent else "error_mismatch",
            actual_columns=actual.columns,
            expected_columns=expected.columns,
            actual_row_count=actual.row_count,
            expected_row_count=expected.row_count,
        )
    if actual.row_count != expected.row_count:
        return EquivalenceResult(
            equivalent=False,
            reason="row_count_mismatch",
            actual_columns=actual.columns,
            expected_columns=expected.columns,
            actual_row_count=actual.row_count,
            expected_row_count=expected.row_count,
        )
    if column_order_sensitive:
        columns_match = actual.columns == expected.columns
    else:
        columns_match = Counter(actual.columns) == Counter(expected.columns)
    if not columns_match:
        return EquivalenceResult(
            equivalent=False,
            reason="column_mismatch",
            actual_columns=actual.columns,
            expected_columns=expected.columns,
            actual_row_count=actual.row_count,
            expected_row_count=expected.row_count,
        )

    actual_rows = actual.comparison_rows
    expected_rows = expected.comparison_rows
    if actual.row_count > len(actual_rows) or expected.row_count > len(expected_rows):
        actual_hash = (
            actual.ordered_result_hash if order_sensitive else actual.unordered_result_hash
        ) or actual.result_hash
        expected_hash = (
            expected.ordered_result_hash if order_sensitive else expected.unordered_result_hash
        ) or expected.result_hash
        return EquivalenceResult(
            equivalent=actual_hash == expected_hash,
            reason="large_result_hash" if actual_hash == expected_hash else "large_result_hash_mismatch",
            actual_columns=actual.columns,
            expected_columns=expected.columns,
            actual_row_count=actual.row_count,
            expected_row_count=expected.row_count,
            compared_rows=min(len(actual_rows), len(expected_rows)),
            used_hash=True,
        )
    if order_sensitive:
        equivalent = len(actual_rows) == len(expected_rows) and all(
            _rows_equal(left, right, numeric_tolerance)
            for left, right in zip(actual_rows, expected_rows)
        )
    else:
        unmatched = list(expected_rows)
        equivalent = True
        for actual_row in actual_rows:
            match_index = next(
                (index for index, expected_row in enumerate(unmatched)
                 if _rows_equal(actual_row, expected_row, numeric_tolerance)),
                None,
            )
            if match_index is None:
                equivalent = False
                break
            unmatched.pop(match_index)
        equivalent = equivalent and not unmatched
    return EquivalenceResult(
        equivalent=equivalent,
        reason="equal" if equivalent else "row_mismatch",
        actual_columns=actual.columns,
        expected_columns=expected.columns,
        actual_row_count=actual.row_count,
        expected_row_count=expected.row_count,
        compared_rows=len(actual_rows),
    )


__all__ = [
    "COMPARISON_SAMPLE_LIMIT",
    "PREVIEW_LIMIT",
    "EquivalenceResult",
    "artifact_error",
    "artifact_from_rows",
    "compare_artifacts",
    "normalize_value",
]
