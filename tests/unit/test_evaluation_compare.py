"""Comparison and report serialization tests."""

import json

from api.evaluation.compare import compare_reports
from api.evaluation.models import (
    EvaluationReport,
    EvaluationResult,
    PipelineInvocationRecord,
    StageLatency,
)
from api.evaluation.report import (
    _gold_schema_requirements,
    _schema_coverage_summary,
    _trace_schema_snapshot,
    read_report,
    render_markdown_report,
    write_markdown_report,
    write_report,
)


def _report(*pairs: tuple[str, bool], metadata=None) -> EvaluationReport:
    return EvaluationReport(
        results=[
            EvaluationResult(test_case_id=case_id, passed=passed, score=float(passed), status="passed" if passed else "failed")
            for case_id, passed in pairs
        ],
        metadata=metadata or {},
    ).finalize()


def test_compare_reports_classifies_transitions_and_gate():
    baseline = _report(("keep", True), ("regress", True), ("old", False))
    candidate = _report(("keep", True), ("regress", False), ("new", True))
    comparison = compare_reports(baseline, candidate, fail_on_regression=True)
    assert comparison.newly_passed == []
    assert comparison.regressions == ["regress"]
    assert comparison.added_cases == ["new"]
    assert comparison.removed_cases == ["old"]
    assert comparison.pass_rate_delta == candidate.pass_rate - baseline.pass_rate
    assert comparison.should_fail


def test_report_write_is_explicit_atomic_bounded_and_redacted(tmp_path):
    report = _report(
        ("one", True),
        metadata={
            "message": "postgresql://db.example/sales password=secret",
            "preview": ["https://internal.example/result"],
            "api_key": "raw-secret-value",
            "dsn": "postgresql://db.example/another",
            "nested": {"authorization": "Bearer raw-token"},
        },
    )
    destination = tmp_path / "out" / "report.json"
    write_report(report, destination)
    payload = destination.read_text(encoding="utf-8")
    assert "db.example" not in payload
    assert "internal.example" not in payload
    assert "password=secret" not in payload
    assert "raw-secret-value" not in payload
    assert "raw-token" not in payload
    assert len(json.loads(payload)["results"]) == 1
    loaded = read_report(destination)
    assert loaded.results[0].test_case_id == "one"
    assert report.json_bytes() == report.json_bytes()


def test_markdown_report_is_readable_and_redacted(tmp_path):
    report = _report(
        ("one", False),
        metadata={
            "model": "test-model",
            "endpoint": "https://internal.example/v1",
            "api_key": "raw-secret-value",
        },
    )
    result = report.results[0]
    result.difficulty = "hard"
    result.text2sql_passed = False
    result.pipeline_end_to_end_passed = False
    result.issue_tags = ["sql_execution_error"]
    result.final_sql = "SELECT missing_column FROM example"
    result.trace = [PipelineInvocationRecord(
        stage="analysis",
        status="error",
        error_code="analysis_failed",
        output_summary={
            "cause_type": "ModelTimeoutError",
            "provider_code": "model_timeout",
            "retryable": True,
        },
    )]
    report.finalize()
    destination = tmp_path / "report.md"

    write_markdown_report(report, destination, source_json="report.json")

    payload = destination.read_text(encoding="utf-8")
    assert "# Text2SQL 评测报告" in payload
    assert "## 总体结果" in payload
    assert "## 逐题结果" in payload
    assert "## 难度与通过情况" in payload
    assert "| hard | 1 | 0（0.00%） | 1（100.00%） | 100.00% |" in payload
    assert "| 用例 | 难度 | 状态 |" in payload
    assert "- 难度：hard" in payload
    assert "### `one`" in payload
    assert "SELECT missing_column FROM example" in payload
    assert "ModelTimeoutError" in payload
    assert "model_timeout" in payload
    assert "| 是 |" in payload
    assert "report.json" in payload
    assert "internal.example" not in payload
    assert "raw-secret-value" not in payload


def test_difficulty_breakdown_is_a_contingency_table(tmp_path):
    report = EvaluationReport(results=[
        EvaluationResult(
            test_case_id="easy-pass", difficulty="easy", passed=True,
            score=1.0, status="passed",
        ),
        EvaluationResult(
            test_case_id="easy-fail", difficulty="easy", passed=False,
            status="failed",
        ),
        EvaluationResult(
            test_case_id="medium-fail", difficulty="medium", passed=False,
            status="failed",
        ),
        EvaluationResult(
            test_case_id="hard-pass", difficulty="hard", passed=True,
            score=1.0, status="passed",
        ),
    ]).finalize()

    assert report.difficulty_breakdown["easy"] == {
        "total": 2,
        "passed": 1,
        "not_passed": 1,
        "pass_rate": 0.5,
        "not_pass_rate": 0.5,
        "case_share": 0.5,
    }

    destination = tmp_path / "difficulty.md"
    write_markdown_report(report, destination)
    payload = destination.read_text(encoding="utf-8")
    assert "| easy | 2 | 1（50.00%） | 1（50.00%） | 50.00% |" in payload
    assert "| medium | 1 | 0（0.00%） | 1（100.00%） | 25.00% |" in payload
    assert "| hard | 1 | 1（100.00%） | 0（0.00%） | 25.00% |" in payload
    assert "| **合计** | **4** | **2（50.00%）** | **2（50.00%）** | **100.00%** |" in payload


def test_markdown_report_includes_stage_latency_metrics(tmp_path):
    report = EvaluationReport(results=[
        EvaluationResult(
            test_case_id="one", passed=True, score=1.0, status="passed",
            trace=[PipelineInvocationRecord(stage="analysis", status="success", duration_ms=10)],
        ),
        EvaluationResult(
            test_case_id="two", passed=False, status="failed",
            trace=[
                PipelineInvocationRecord(stage="analysis", status="success", duration_ms=30),
                PipelineInvocationRecord(stage="analysis", status="success", duration_ms=50),
                PipelineInvocationRecord(stage="schema_retrieval", status="success", duration_ms=0),
            ],
        ),
    ]).finalize()

    assert report.stage_metrics["analysis"] == StageLatency(
        count=3, coverage_count=2, coverage_rate=1.0,
        p50_ms=30.0, p95_ms=48.0, max_ms=50.0,
    )
    assert report.stage_metrics["schema_retrieval"].count == 0
    assert report.stage_metrics["schema_retrieval"].coverage_rate == 0.0
    destination = tmp_path / "stage.md"
    write_markdown_report(report, destination)
    markdown = destination.read_text(encoding="utf-8")
    assert "## 阶段延迟" in markdown
    assert "| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |" in markdown
    assert "| `analysis` | 3 | 2 | 100.00% | 30.00 | 48.00 | 50.00 |" in markdown
    assert "| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — |" in markdown


def test_stage_latency_reports_explicit_timeout_and_retry_signals():
    report = EvaluationReport(results=[
        EvaluationResult(
            test_case_id="one", passed=False, status="failed",
            trace=[
                PipelineInvocationRecord(
                    stage="analysis", status="success", duration_ms=10,
                ),
                PipelineInvocationRecord(
                    stage="analysis#2", status="success", duration_ms=20,
                ),
                PipelineInvocationRecord(
                    stage="schema_retrieval", status="timed_out",
                    error_code="schema_timeout",
                ),
            ],
        ),
        EvaluationResult(
            test_case_id="two", passed=False, status="failed",
            trace=[
                PipelineInvocationRecord(
                    stage="healing", status="success", duration_ms=5,
                    output_summary={"attempts": 3},
                ),
            ],
        ),
    ]).finalize()

    assert report.stage_metrics["analysis"] == StageLatency(
        count=2, coverage_count=1, coverage_rate=0.5,
        p50_ms=15.0, p95_ms=19.5, max_ms=20.0,
        timeout_count=0, retry_count=1,
    )
    assert report.stage_metrics["schema_retrieval"].timeout_count == 1
    assert report.stage_metrics["schema_retrieval"].count == 0
    assert report.stage_metrics["healing"].retry_count == 2
    markdown = render_markdown_report(report)
    assert "| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 1 | — |" in markdown
    assert "| `healing` | 1 | 1 | 50.00% | 5.00 | 5.00 | 5.00 | 0 | 2 |" in markdown


def test_legacy_report_defaults_to_end_to_end_evaluation_mode(tmp_path):
    destination = tmp_path / "legacy.json"
    destination.write_text(json.dumps({
        "report_version": "p1-evaluation-2",
        "results": [{"test_case_id": "old", "passed": True}],
    }), encoding="utf-8")

    report = read_report(destination)

    assert report.evaluation_mode == "end_to_end"
    assert report.results[0].test_case_id == "old"


def test_markdown_report_summarizes_trace_causes_and_schema_rounds():
    report = EvaluationReport(results=[
        EvaluationResult(
            test_case_id="round-pass", difficulty="easy", passed=True,
            score=1.0, status="passed", final_sql="SELECT 1",
            trace=[
                PipelineInvocationRecord(
                    stage="schema_retrieval", status="success",
                    output_summary={
                        "source": "initial_schema",
                        "returned_table_names": ["orders", "customers"],
                    },
                ),
                PipelineInvocationRecord(
                    stage="sql_query", status="success",
                    output_summary={"termination_reason": "no_rewrite_descriptions"},
                ),
            ],
        ),
        EvaluationResult(
            test_case_id="round-fail", difficulty="hard", passed=False,
            status="failed", final_sql="SELECT order_id FROM orders LIMIT 100",
            issue_tags=["result_mismatch:row_count_mismatch"],
            trace=[
                PipelineInvocationRecord(
                    stage="schema_reexploration", status="success",
                    output_summary={
                        "source": "rewrite_retrieval",
                        "reason": "no_new_tables",
                        "round": 1,
                        "returned_table_names": ["orders"],
                        "new_table_names": [],
                        "pruning_accepted_table_names": ["audit_log"],
                    },
                ),
                PipelineInvocationRecord(
                    stage="analysis_fallback", status="success",
                    output_summary={
                        "source": "fallback",
                        "reason": "max_rounds_exhausted",
                        "method": "deterministic_probe",
                        "deterministic_probe": True,
                    },
                ),
            ],
        ),
    ]).finalize()

    markdown = render_markdown_report(report)

    assert "## Trace 诊断分布" in markdown
    assert "retrieval quality/convergence failure" in markdown
    assert "deterministic probe" in markdown
    assert "semantic mismatch" in markdown
    assert "## 逐题 Trace 诊断" in markdown
    assert "initial_schema" in markdown
    assert "rewrite_retrieval" in markdown
    assert "no_rewrite_descriptions" in markdown
    assert "no_new_tables" in markdown
    assert "orders" in markdown
    assert "Pruned tables" in markdown
    assert "audit_log" in markdown
    assert "Pipeline outcome" in markdown


def test_markdown_report_is_safe_for_legacy_table_name_payloads():
    report = EvaluationReport(results=[
        EvaluationResult(
            test_case_id="unsafe", passed=False, status="failed",
            trace=[PipelineInvocationRecord(
                stage="schema_retrieval", status="success",
                output_summary={
                    "source": "initial_schema",
                    "returned_table_names": [
                        "orders",
                        "SELECT password=secret FROM users",
                        "mysql://user:secret@example.invalid/db",
                    ],
                },
            )],
        ),
    ]).finalize()

    markdown = render_markdown_report(report)

    assert "orders" in markdown
    assert "password=secret" not in markdown
    assert "example.invalid" not in markdown


def test_gold_schema_parser_handles_aliases_unique_columns_and_stars():
    parsed = _gold_schema_requirements(
        "SELECT o.id, o.created_at FROM orders AS o WHERE o.id > 1",
    )
    assert parsed["status"] == "parsed"
    assert parsed["required_tables"] == ["orders"]
    assert parsed["required_columns"] == ["orders.id", "orders.created_at"]
    assert parsed["columns_known"] is True

    star = _gold_schema_requirements("SELECT * FROM orders")
    assert star["required_tables"] == ["orders"]
    assert star["required_columns"] == []
    assert star["columns_known"] is True


def test_gold_schema_parser_does_not_guess_ambiguous_columns_or_cte_tables():
    ambiguous = _gold_schema_requirements(
        "SELECT id FROM orders o JOIN customers c ON o.id = c.id",
    )
    assert ambiguous["required_tables"] == ["orders", "customers"]
    assert "id" in ambiguous["unknown_columns"]
    assert ambiguous["columns_known"] is False

    cte = _gold_schema_requirements(
        "WITH recent AS (SELECT o.id FROM orders o) "
        "SELECT recent.id FROM recent",
    )
    assert cte["status"] == "parsed"
    assert cte["required_tables"] == ["orders"]
    assert "recent" not in {name.casefold() for name in cte["required_tables"]}
    assert cte["required_columns"] == ["orders.id"]
    assert cte["columns_known"] is True

    derived = _gold_schema_requirements(
        "SELECT x.id FROM (SELECT id FROM orders) AS x",
    )
    assert derived["required_tables"] == ["orders"]
    assert derived["required_columns"] == ["orders.id"]
    assert derived["columns_known"] is True


def test_trace_schema_snapshot_prefers_analysis_and_falls_back_per_field():
    result = {
        "trace": [
            {
                "stage": "schema_retrieval",
                "output_summary": {
                    "final_schema_table_names": ["old_table"],
                    "final_schema_column_refs": ["old_table.old_col"],
                },
            },
            {
                "stage": "analysis",
                "output_summary": {
                    "final_schema_table_names": ["new_table"],
                },
            },
            {
                "stage": "schema_reexploration",
                "output_summary": {
                    "final_schema_column_refs": ["new_table.new_col"],
                },
            },
        ],
    }
    snapshot = _trace_schema_snapshot(result)
    assert snapshot["table_names"] == ["new_table"]
    assert snapshot["column_refs"] == ["new_table.new_col"]
    assert snapshot["tables_available"] is True
    assert snapshot["columns_available"] is True


def test_schema_coverage_metrics_use_all_cases_and_build_sql_matrix():
    results = [
        EvaluationResult(
            test_case_id="complete", passed=True, text2sql_passed=True,
            status="passed", final_sql=None,
            trace=[PipelineInvocationRecord(
                stage="analysis", status="success", output_summary={
                    "final_schema_table_names": ["Orders"],
                    "final_schema_column_refs": ["orders.id", "orders.total"],
                },
            )],
        ),
        EvaluationResult(
            test_case_id="incomplete", passed=False, text2sql_passed=False,
            status="failed", final_sql=None,
            trace=[PipelineInvocationRecord(
                stage="analysis", status="success", output_summary={
                    "final_schema_table_names": ["orders"],
                    "final_schema_column_refs": ["orders.id"],
                },
            )],
        ),
    ]
    report = EvaluationReport(results=results).finalize()
    dataset = {"cases": [
        {
            "id": "complete", "dialect": "mysql",
            "ground_truth_sql": "SELECT id, total FROM orders",
        },
        {
            "id": "incomplete", "dialect": "mysql",
            "ground_truth_sql": "SELECT id, total FROM orders",
        },
    ]}
    summary = _schema_coverage_summary(
        report.model_dump(mode="json", exclude_none=True)["results"], dataset,
    )
    assert summary["total"] == 2
    assert summary["table_complete_count"] == 2
    assert summary["column_complete_count"] == 1
    assert summary["strict_complete_count"] == 1
    assert summary["strict_complete_rate"] == 0.5
    assert summary["matrix"]["passed"] == {"complete": 1, "incomplete": 0, "total": 1}
    assert summary["matrix"]["failed"] == {"complete": 0, "incomplete": 1, "total": 1}
    markdown = render_markdown_report(report, dataset=dataset)
    assert "## Gold Schema 召回覆盖" in markdown
    assert "严格表+列召回率（主指标）" in markdown
    assert "| 通过 | 1 | 0 | 1 |" in markdown
    assert "| 失败 | 0 | 1 | 1 |" in markdown


def test_schema_coverage_does_not_depend_on_agent_sql_and_reports_gold_parse_failures():
    result = EvaluationResult(
        test_case_id="gold-only", passed=False, status="failed", final_sql=None,
        trace=[PipelineInvocationRecord(
            stage="schema_retrieval", status="success", output_summary={
                "final_schema_table_names": ["orders"],
                "final_schema_column_refs": ["orders.id"],
            },
        )],
    )
    report = EvaluationReport(results=[result]).finalize()
    dataset = {"cases": [{
        "id": "gold-only", "dialect": "mysql",
        "ground_truth_sql": "SELECT id FROM orders",
    }]}
    summary = _schema_coverage_summary(
        report.model_dump(mode="json", exclude_none=True)["results"], dataset,
    )
    assert summary["strict_complete_count"] == 1
    assert summary["gold_parse_failed_count"] == 0
    assert "gold-only" in render_markdown_report(report, dataset=dataset)

    broken = {"cases": [{
        "id": "gold-only", "dialect": "mysql",
        "ground_truth_sql": "SELECT ( FROM orders",
    }]}
    broken_summary = _schema_coverage_summary(
        report.model_dump(mode="json", exclude_none=True)["results"], broken,
    )
    assert broken_summary["gold_parse_failed_count"] == 1
    assert broken_summary["strict_complete_count"] == 0
