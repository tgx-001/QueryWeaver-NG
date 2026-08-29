"""Contract and invariant tests for the Pipeline V2 model layer."""

import pytest

from api.pipeline_v2 import (
    DatabaseContext,
    PipelineError,
    QueryInput,
    RetrievedContext,
    ReplanningState,
    SqlCandidate,
    StageResult,
    TableContext,
)


def test_query_and_context_models_copy_collection_defaults():
    query = QueryInput(
        request_id="req-1",
        user_id="user-1",
        graph_id="graph-1",
        question="show rows",
        chat_history=["previous"],
        use_user_rules=False,
        use_memory=True,
    )
    assert query.chat_history == ("previous",)
    assert isinstance(query.chat_history, tuple)
    first = StageResult.success(value={"value": 1})
    second = StageResult.success(value={"value": 2})
    with pytest.raises(TypeError):
        first.metadata["stage"] = "one"
    assert "stage" not in second.metadata


def test_database_context_has_capability_reference_not_connection_url():
    context = DatabaseContext(
        database_id="db-1",
        database_type="postgresql",
        connection_ref="profile:db-1",
        capabilities=("read",),
        dialect="postgres",
        db_description="fixture database",
        user_rules="read only",
    )
    assert context.capabilities == ("read",)
    assert not hasattr(context, "db_url")
    with pytest.raises(ValueError, match="connection_ref"):
        DatabaseContext("db-1", "postgresql", "postgresql://host/db")
    with pytest.raises(ValueError, match="connection_ref"):
        DatabaseContext("db-1", "postgresql", "user:password@host")


def test_schema_and_replanning_invariants():
    table = TableContext("orders", columns=["id", "amount"])
    retrieved = RetrievedContext(
        tables=[table], token_count=10,
        metric_context="metric definitions", memory_context="prior context",
    )
    assert retrieved.tables == (table,)
    with pytest.raises(ValueError):
        TableContext("")
    with pytest.raises(ValueError):
        RetrievedContext(token_count=-1)
    assert ReplanningState(current_round=1, max_rounds=2).current_round == 1
    with pytest.raises(ValueError):
        ReplanningState(current_round=3, max_rounds=2)


def test_sql_candidate_and_pipeline_error_keep_stable_public_contract():
    candidate = SqlCandidate(
        "SELECT 1", "postgresql", signature="sig-1", confidence=0.9,
        explanation="constant", missing_information="", ambiguities="",
        replanning=ReplanningState(),
    )
    assert candidate.source == "generated"
    cause = RuntimeError("private details")
    error = PipelineError("stage_failed", "analysis", False, "stage failed", cause=cause)
    assert error.to_dict() == {
        "code": "stage_failed",
        "stage": "analysis",
        "retryable": False,
        "public_message": "stage failed",
    }
    assert "private details" not in repr(error.to_dict())
    private_error = PipelineError(
        "bad", "analysis", False,
        "password=raw token and postgresql://db.example/sales",
    )
    assert "raw token" not in private_error.public_message
    assert "db.example" not in private_error.public_message
    with pytest.raises(ValueError):
        SqlCandidate("SELECT 1", "postgresql", confidence=1.1)
    with pytest.raises(ValueError):
        SqlCandidate("", "postgresql")


def test_stage_result_status_invariants_and_factories():
    success = StageResult.success("value", stage="analysis")
    skipped = StageResult.skipped("not applicable", stage="healing")
    rejected = StageResult.rejected("policy rejected", stage="governance")
    failed = StageResult.failed(reason="failed", stage="execution")
    timed_out = StageResult.timed_out(stage="execution")
    assert [item.status for item in (success, skipped, rejected, failed, timed_out)] == [
        "success", "skipped", "rejected", "failed", "timed_out",
    ]
    assert success.to_dict()["value"] == "value"
    assert "value" not in skipped.to_dict()
    with pytest.raises(TypeError):
        success.metadata["nested"] = {"blocked": True}
    with pytest.raises(ValueError, match="only success"):
        StageResult("failed", value="not allowed", reason="bad")
    with pytest.raises(ValueError, match="cannot carry an error"):
        StageResult("success", error=PipelineError("x", "stage", False, "x"))
    with pytest.raises(ValueError, match="requires error or reason"):
        StageResult("failed")
    with pytest.raises(ValueError, match="requires a reason"):
        StageResult("skipped")
