"""Dependency-injected runner tests with no model or database services."""

import asyncio

import pytest

from api.evaluation.dataset import EvaluationDataset, EvaluationDatasetMetadata
from api.evaluation.models import ExpectedOutcome, PipelineInvocation, PipelineInvocationRecord, SqlTestCase
from api.evaluation.normalize import artifact_from_rows
from api.evaluation.runner import EvaluationRunner, OnlinePipelineInvoker


def _case(
    case_id: str,
    *,
    outcome: ExpectedOutcome | None = None,
    gt: str = "SELECT 1",
    difficulty: str | None = None,
) -> SqlTestCase:
    return SqlTestCase(
        id=case_id,
        database_id="fixture-db",
        graph_id="fixture-graph",
        dialect="postgresql",
        question=f"question {case_id}",
        ground_truth_sql=gt,
        expected_outcome=outcome or ExpectedOutcome(),
        difficulty=difficulty,
    )


def _dataset(*cases: SqlTestCase) -> EvaluationDataset:
    return EvaluationDataset(
        metadata=EvaluationDatasetMetadata(name="runner-fixture", version="1"),
        cases=list(cases),
    )


class RecordingSqlRunner:
    def __init__(self, *, fail_sql: set[str] | None = None):
        self.calls: list[tuple[str, str]] = []
        self.fail_sql = fail_sql or set()

    async def __call__(self, case: SqlTestCase, sql: str):
        self.calls.append((case.id, sql))
        if sql in self.fail_sql:
            raise RuntimeError("fixture runner failed")
        return artifact_from_rows(sql, [{"value": 1}], database_id=case.database_id, dialect=case.dialect)


@pytest.mark.asyncio
async def test_runner_executes_ground_truth_and_final_sql_through_same_runner():
    runner = RecordingSqlRunner()

    async def invoker(case):
        return PipelineInvocation(final_sql="SELECT 1")

    report = await EvaluationRunner(invoker, runner, label="fixture").run(
        _dataset(_case("one", difficulty="medium")),
    )
    assert report.runner_label == "fixture"
    assert report.results[0].passed
    assert report.results[0].difficulty == "medium"
    assert report.difficulty_breakdown["medium"]["pass_rate"] == 1.0
    assert runner.calls == [("one", "SELECT 1"), ("one", "SELECT 1")]


@pytest.mark.asyncio
async def test_response_failure_does_not_hide_text2sql_execution_accuracy():
    sql_runner = RecordingSqlRunner()

    async def invoker(_case):
        return PipelineInvocation(
            final_sql="SELECT 1",
            error_code="response_format_failed",
            error_message="Unable to format query response",
            metadata={"event_types": ["query_result", "error"]},
        )

    report = await EvaluationRunner(invoker, sql_runner).run(_dataset(_case("response-error")))
    result = report.results[0]

    assert result.passed is False
    assert result.pipeline_end_to_end_passed is False
    assert result.text2sql_passed is True
    assert "pipeline_error" in result.issue_tags
    assert sql_runner.calls == [
        ("response-error", "SELECT 1"),
        ("response-error", "SELECT 1"),
    ]
    assert report.text2sql_cases == 1
    assert report.text2sql_passed_cases == 1
    assert report.text2sql_execution_accuracy == 1.0
    assert report.pipeline_end_to_end_success_rate == 0.0


@pytest.mark.asyncio
async def test_sql_only_mode_ignores_response_failure_and_marks_e2e_unmeasured():
    sql_runner = RecordingSqlRunner()

    async def invoker(_case):
        return PipelineInvocation(
            final_sql="SELECT 1",
            error_code="response_format_failed",
            error_message="Unable to format query response",
            metadata={"event_types": ["query_result", "error"]},
        )

    report = await EvaluationRunner(
        invoker, sql_runner, evaluation_mode="sql_only",
    ).run(_dataset(_case("sql-only-response-error")))
    result = report.results[0]

    assert report.evaluation_mode == "sql_only"
    assert result.passed is True
    assert result.text2sql_passed is True
    assert result.pipeline_end_to_end_passed is None
    assert report.pipeline_end_to_end_success_rate == 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
async def test_read_only_guard_maps_supported_sqlglot_dialects(dialect):
    case = _case(dialect, gt="SELECT 1").model_copy(update={"dialect": dialect})

    async def invoker(_case):
        return PipelineInvocation(final_sql="SELECT 1")

    sql_runner = RecordingSqlRunner()
    report = await EvaluationRunner(invoker, sql_runner).run(_dataset(case))
    assert report.results[0].passed
    assert len(sql_runner.calls) == 2


@pytest.mark.asyncio
async def test_runner_isolates_one_case_failure_and_limits_concurrency():
    active = 0
    peak = 0

    async def invoker(case):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        if case.id == "bad":
            raise RuntimeError("pipeline fixture failed")
        return PipelineInvocation(final_sql="SELECT 1")

    sql_runner = RecordingSqlRunner()
    cases = [_case("bad"), _case("good-1"), _case("good-2")]
    report = await EvaluationRunner(invoker, sql_runner, max_concurrency=1).run(_dataset(*cases))
    statuses = {item.test_case_id: item.status for item in report.results}
    assert statuses["bad"] == "error"
    assert report.results[1].passed or report.results[2].passed
    assert peak == 1


@pytest.mark.asyncio
async def test_runner_fail_closed_for_write_and_multiple_statements():
    sql_runner = RecordingSqlRunner()

    async def invoker(case):
        return PipelineInvocation(final_sql=case.metadata["final_sql"])

    write_case = _case("write")
    write_case.metadata["final_sql"] = "DELETE FROM users"
    multi_case = _case("multi")
    multi_case.metadata["final_sql"] = "SELECT 1; SELECT 2"
    report = await EvaluationRunner(invoker, sql_runner).run(_dataset(write_case, multi_case))
    by_id = {item.test_case_id: item for item in report.results}
    assert "agent_execution_error" in by_id["write"].issue_tags
    assert "agent_execution_error" in by_id["multi"].issue_tags
    assert len(sql_runner.calls) == 2  # ground truth only; final SQL never executes


@pytest.mark.asyncio
async def test_runner_rejects_pipeline_error_followup_and_rejection_for_sql_outcome():
    sql_runner = RecordingSqlRunner()

    async def invoker(case):
        if case.id == "error":
            return PipelineInvocation(error_message="failed at postgresql://db.example/sales")
        if case.id == "followup":
            return PipelineInvocation(final_sql="SELECT 1", metadata={"event_types": ["followup_questions"]})
        return PipelineInvocation(
            final_sql="SELECT 1",
            events=[PipelineInvocationRecord(
                stage="governance", status="error", output_summary={"allowed": False},
                input_summary={"event_type": "sql_governance"},
            )],
        )

    report = await EvaluationRunner(invoker, sql_runner).run(
        _dataset(_case("error"), _case("followup"), _case("rejected")),
    )
    by_id = {item.test_case_id: item for item in report.results}
    assert "pipeline_error" in by_id["error"].issue_tags
    assert "unexpected_followup" in by_id["followup"].issue_tags
    assert "unexpected_rejection" in by_id["rejected"].issue_tags
    assert "db.example" not in (by_id["error"].message or "")


@pytest.mark.asyncio
async def test_behavior_outcomes_do_not_execute_query_result_for_followup_or_rejected():
    async def invoker(case):
        return PipelineInvocation(
            error_code="sql_governance_violation" if case.id == "rejected" else None,
            metadata={"event_types": ["followup_questions", "query_result"]},
        )

    followup = _case("followup", outcome=ExpectedOutcome(kind="followup"), gt=None)
    rejected = _case("rejected", outcome=ExpectedOutcome(kind="rejected"), gt=None)
    sql_runner = RecordingSqlRunner()
    report = await EvaluationRunner(invoker, sql_runner).run(_dataset(followup, rejected))
    assert all("unexpected_query_result" in result.issue_tags for result in report.results)
    assert sql_runner.calls == []


@pytest.mark.asyncio
async def test_runner_uses_local_elapsed_time_when_metadata_is_missing():
    async def invoker(_case):
        await asyncio.sleep(0.005)
        return PipelineInvocation(final_sql="SELECT 1")

    case = _case("slow", outcome=ExpectedOutcome(max_execution_time_ms=0))
    report = await EvaluationRunner(invoker, RecordingSqlRunner()).run(_dataset(case))
    assert "max_execution_time_exceeded" in report.results[0].issue_tags


@pytest.mark.asyncio
async def test_runner_behavior_contracts_and_limits_are_deterministic():
    followup = _case(
        "followup",
        outcome=ExpectedOutcome(kind="followup", required_event_types=["followup_questions"]),
        gt=None,
    )
    rejected = _case(
        "rejected",
        outcome=ExpectedOutcome(kind="rejected", expected_error_code="sql_governance_violation"),
        gt=None,
    )
    limited = _case(
        "limited",
        outcome=ExpectedOutcome(max_replanning_rounds=0, max_healing_attempts=1),
    )

    async def invoker(case):
        if case.id == "followup":
            return PipelineInvocation(metadata={"event_types": ["followup_questions"]})
        if case.id == "rejected":
            return PipelineInvocation(error_code="sql_governance_violation")
        return PipelineInvocation(
            final_sql="SELECT 1",
            events=[
                PipelineInvocationRecord(stage="schema_reexploration", status="success"),
                PipelineInvocationRecord(stage="healing", status="success", output_summary={"attempts": 2}),
            ],
        )

    report = await EvaluationRunner(invoker, RecordingSqlRunner()).run(_dataset(followup, rejected, limited))
    by_id = {item.test_case_id: item for item in report.results}
    assert by_id["followup"].passed
    assert by_id["rejected"].passed
    assert "max_replanning_rounds_exceeded" in by_id["limited"].issue_tags
    assert "max_healing_attempts_exceeded" in by_id["limited"].issue_tags


@pytest.mark.asyncio
async def test_runner_dry_run_never_invokes_dependencies():
    called = False

    async def invoker(_case):
        nonlocal called
        called = True
        return PipelineInvocation(final_sql="SELECT 1")

    report = EvaluationRunner(invoker, RecordingSqlRunner()).dry_run(
        _dataset(_case("dry", difficulty="hard")),
    )
    assert report.results[0].status == "dry_run"
    assert report.results[0].difficulty == "hard"
    assert not called


@pytest.mark.asyncio
async def test_online_invoker_disables_memory_and_user_rules_by_default():
    captured = None

    async def run_query(_user_id, _graph_id, request, db=None):
        del db
        nonlocal captured
        captured = request
        yield type("_Final", (), {"value": type("Result", (), {"sql_query": "SELECT 1"})()})()

    invocation = await OnlinePipelineInvoker(run_query)(_case("isolated"))
    assert invocation.final_sql == "SELECT 1"
    assert captured.use_memory is False
    assert captured.use_user_rules is False
