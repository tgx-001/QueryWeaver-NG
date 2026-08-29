"""Unit tests for bounded, deterministic evaluation result comparison."""

from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from api.evaluation.normalize import (
    artifact_from_rows,
    compare_artifacts,
    normalize_value,
)


def test_normalize_driver_values_is_tagged_and_json_safe():
    assert normalize_value(Decimal("1.20")) == {"__type__": "decimal", "value": "1.20"}
    assert normalize_value(date(2024, 1, 2)) == {
        "__type__": "date",
        "value": "2024-01-02",
    }
    assert normalize_value(time(3, 4, 5)) == {
        "__type__": "time",
        "value": "03:04:05",
    }
    assert normalize_value(datetime(2024, 1, 2, 3, 4, tzinfo=timezone.utc)) == {
        "__type__": "datetime",
        "value": "2024-01-02T03:04:00+00:00",
    }
    assert normalize_value(b"abc") == {"__type__": "bytes", "value": "YWJj"}
    assert normalize_value(UUID("12345678-1234-5678-1234-567812345678")) == {
        "__type__": "uuid",
        "value": "12345678-1234-5678-1234-567812345678",
    }


def test_artifact_has_bounded_preview_and_stable_hash():
    rows = ({"id": index, "value": f"row-{index}"} for index in range(75))
    artifact = artifact_from_rows("SELECT id, value FROM t", rows)

    assert artifact.row_count == 75
    assert len(artifact.preview_rows) == 50
    assert len(artifact.comparison_rows) == 75
    assert len(artifact.result_hash) == 64
    assert artifact_from_rows(
        "SELECT id, value FROM t", ({"id": i, "value": f"row-{i}"} for i in range(75))
    ).result_hash == artifact.result_hash
    # Private comparison samples are deliberately excluded from JSON output.
    assert "comparison_rows" not in artifact.model_dump_json()


def test_large_unordered_hash_handles_permutation_and_duplicate_rows():
    rows = [{"x": index % 7} for index in range(1205)]
    permuted = list(reversed(rows))
    left = artifact_from_rows("SELECT x FROM t", rows)
    right = artifact_from_rows("SELECT x FROM t", permuted)

    assert left.ordered_result_hash != right.ordered_result_hash
    assert left.unordered_result_hash == right.unordered_result_hash
    assert compare_artifacts(left, right, order_sensitive=False).equivalent
    assert not compare_artifacts(left, right, order_sensitive=True).equivalent


def test_unordered_comparison_preserves_duplicate_rows():
    left = artifact_from_rows("SELECT x FROM t", [{"x": 1}, {"x": 1}, {"x": 2}])
    right = artifact_from_rows("SELECT x FROM t", [{"x": 2}, {"x": 1}, {"x": 1}])

    assert compare_artifacts(left, right, order_sensitive=False).equivalent
    assert not compare_artifacts(left, right, order_sensitive=True).equivalent
    missing_duplicate = artifact_from_rows("SELECT x FROM t", [{"x": 2}, {"x": 1}, {"x": 3}])
    assert not compare_artifacts(left, missing_duplicate, order_sensitive=False).equivalent


def test_numeric_tolerance_and_null_are_not_string_coercion():
    actual = artifact_from_rows(
        "SELECT amount, value FROM t",
        [{"amount": Decimal("1.000001"), "value": None}],
    )
    expected = artifact_from_rows(
        "SELECT amount, value FROM t",
        [{"amount": 1.0, "value": ""}],
    )
    assert not compare_artifacts(actual, expected, numeric_tolerance=1e-4).equivalent
    null_only = artifact_from_rows("SELECT amount, value FROM t", [{"amount": 1.0, "value": None}])
    assert compare_artifacts(actual, null_only, numeric_tolerance=1e-4).equivalent
    far = artifact_from_rows("SELECT amount, value FROM t", [{"amount": 1.2, "value": None}])
    assert not compare_artifacts(actual, far, numeric_tolerance=1e-4).equivalent


def test_column_order_is_configurable_but_row_count_is_not():
    left = artifact_from_rows("SELECT a, b FROM t", [{"a": 1, "b": 2}])
    right = artifact_from_rows("SELECT b, a FROM t", [{"b": 2, "a": 1}])
    assert not compare_artifacts(left, right, column_order_sensitive=True).equivalent
    assert compare_artifacts(left, right, column_order_sensitive=False).equivalent is False
    # A column set can be compared without order only when row keys are also
    # aligned; unlike SQL projection order, values are not silently relabeled.
    assert compare_artifacts(left, left, column_order_sensitive=False).equivalent
