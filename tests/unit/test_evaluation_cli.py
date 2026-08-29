"""CLI behavior tests without subprocesses or external profiles."""

import json

from api.evaluation.cli import main


def _write_dataset(path):
    path.write_text(json.dumps({
        "id": "one",
        "database_id": "db",
        "graph_id": "graph",
        "dialect": "postgresql",
        "question": "one",
        "ground_truth_sql": "SELECT 1",
        "tags": ["smoke"],
        "difficulty": "easy",
    }) + "\n", encoding="utf-8")


def test_cli_validate_and_filter(tmp_path, capsys):
    dataset = tmp_path / "cases.jsonl"
    _write_dataset(dataset)
    assert main(["validate", str(dataset), "--tag", "smoke"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["case_count"] == 1
    assert payload["case_ids"] == ["one"]


def test_cli_run_requires_explicit_profile_but_supports_dry_run(tmp_path, capsys):
    dataset = tmp_path / "cases.jsonl"
    output = tmp_path / "dry.json"
    _write_dataset(dataset)
    assert main(["run", str(dataset), "--output", str(output)]) == 2
    assert "profile resolver" in capsys.readouterr().err
    assert main(["run", str(dataset), "--dry-run", "--output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["results"][0]["status"] == "dry_run"


def test_cli_accepts_explicit_sql_only_evaluation_mode(tmp_path):
    dataset = tmp_path / "cases.jsonl"
    output = tmp_path / "dry-sql-only.json"
    _write_dataset(dataset)
    assert main([
        "run", str(dataset), "--dry-run", "--evaluation-mode", "sql_only",
        "--output", str(output),
    ]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["evaluation_mode"] == "sql_only"


def test_cli_render_creates_markdown_next_to_json(tmp_path, capsys):
    dataset = tmp_path / "cases.jsonl"
    output = tmp_path / "dry.json"
    _write_dataset(dataset)
    assert main(["run", str(dataset), "--dry-run", "--output", str(output)]) == 0

    assert main(["render", str(output), "--dataset", str(dataset)]) == 0

    markdown = output.with_suffix(".md")
    assert capsys.readouterr().out.strip() == str(markdown)
    assert "# Text2SQL 评测报告" in markdown.read_text(encoding="utf-8")
    assert "## Gold Schema 召回覆盖" in markdown.read_text(encoding="utf-8")
    assert "必要表完整召回率" in markdown.read_text(encoding="utf-8")
    assert "| easy | 1 | 0（0.00%） | 1（100.00%） | 100.00% |" in markdown.read_text(
        encoding="utf-8",
    )


def test_cli_compare_returns_nonzero_when_requested_regression_gate(tmp_path):
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    output = tmp_path / "comparison.json"
    baseline.write_text(json.dumps({
        "results": [{"test_case_id": "one", "passed": True, "score": 1, "status": "passed"}],
    }), encoding="utf-8")
    candidate.write_text(json.dumps({
        "results": [{"test_case_id": "one", "passed": False, "score": 0, "status": "failed"}],
    }), encoding="utf-8")
    assert main([
        "compare", str(baseline), str(candidate),
        "--output", str(output), "--fail-on-regression",
    ]) == 1
    assert json.loads(output.read_text(encoding="utf-8"))["regressions"] == ["one"]
