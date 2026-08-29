"""Dataset loader contract tests."""

import json

import pytest

from api.evaluation.dataset import DatasetValidationError, EvaluationDatasetLoader


def _case(case_id: str, *, tag: str = "smoke", dialect: str = "postgresql") -> dict:
    return {
        "id": case_id,
        "database_id": "fixture-db",
        "graph_id": "fixture-graph",
        "dialect": dialect,
        "question": f"question {case_id}",
        "ground_truth_sql": "SELECT 1",
        "tags": [tag],
    }


def test_loader_supports_metadata_sidecar_and_filters(tmp_path):
    source = tmp_path / "cases.jsonl"
    source.write_text(
        "\n".join([
            json.dumps(_case("a", tag="smoke")),
            json.dumps(_case("b", tag="regression", dialect="mysql")),
            json.dumps(_case("c", tag="smoke")),
        ]) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "cases.jsonl.meta.json").write_text(
        json.dumps({"name": "fixture", "version": "2026-01", "owner": "qa"}),
        encoding="utf-8",
    )

    dataset = EvaluationDatasetLoader().load(source, tags=["smoke"], dialect="postgresql")
    assert dataset.case_ids() == ["a", "c"]
    assert dataset.skipped_cases == 1
    assert dataset.metadata.name == "fixture"
    assert dataset.metadata.version == "2026-01"
    assert dataset.metadata.owner == "qa"


def test_loader_reports_duplicate_ids_with_source_line(tmp_path):
    source = tmp_path / "duplicate.jsonl"
    source.write_text(json.dumps(_case("same")) + "\n" + json.dumps(_case("same")), encoding="utf-8")

    with pytest.raises(DatasetValidationError) as exc_info:
        EvaluationDatasetLoader().load(source)
    message = str(exc_info.value)
    assert "duplicate.jsonl:2" in message
    assert "first seen at line 1" in message


def test_loader_reports_invalid_json_and_blank_lines(tmp_path):
    source = tmp_path / "invalid.jsonl"
    source.write_text("\n{" + "not-json" + "}\n", encoding="utf-8")
    with pytest.raises(DatasetValidationError) as exc_info:
        EvaluationDatasetLoader().load(source)
    assert "invalid.jsonl:2" in str(exc_info.value)
    strict = EvaluationDatasetLoader(reject_blank_lines=True)
    with pytest.raises(DatasetValidationError) as blank_info:
        strict.load(source)
    assert "invalid.jsonl:1" in str(blank_info.value)


def test_loader_accepts_inline_dataset_metadata_and_case_id_filter(tmp_path):
    source = tmp_path / "inline.jsonl"
    source.write_text(
        json.dumps({"_dataset": {"name": "inline", "version": "2"}})
        + "\n"
        + json.dumps(_case("one"))
        + "\n"
        + json.dumps(_case("two")),
        encoding="utf-8",
    )
    dataset = EvaluationDatasetLoader().load(source, case_ids=["two"])
    assert dataset.metadata.name == "inline"
    assert dataset.metadata.version == "2"
    assert dataset.case_ids() == ["two"]
