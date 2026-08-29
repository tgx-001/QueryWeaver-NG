"""Unit tests for the online event-to-evaluation trace adapter."""

from api.core.result_models import QueryMetadata, QueryResult
from api.evaluation.trace_adapter import PipelineEventAdapter, adapt_pipeline_events


def test_adapter_keeps_event_summary_bounded_and_request_correlated():
    sql = "SELECT id FROM users WHERE note = 'private-note'"
    events = [
        {"type": "reasoning_step", "message": "Step 2: Generating SQL", "request_id": "req-7"},
        {"type": "sql_query", "sql_query": sql, "confidence": 0.9},
        {
            "type": "sql_governance",
            "request_id": "req-7",
            "allowed": True,
            "db_url": "postgresql://admin:password@localhost/app",
        },
        {
            "type": "query_result",
            "data": [{"id": 1, "secret": "do-not-copy"}],
            "message": "password=super-secret",
        },
    ]
    result = QueryResult(
        sql_query=sql,
        results=[{"id": 1, "secret": "do-not-copy"}],
        ai_response="one row",
        metadata=QueryMetadata(request_id="req-7", stage_timings={"execution": 2.5}),
    )
    invocation = adapt_pipeline_events(events, result)
    payload = invocation.model_dump_json()

    assert invocation.metadata["request_id"] == "req-7"
    assert "sql_signature" in invocation.metadata
    assert invocation.metadata["row_count"] == 1
    assert invocation.final_sql == sql
    assert all(record.output_summary.get("request_id") == "req-7" for record in invocation.events)
    assert "do-not-copy" not in payload
    assert "postgresql://admin:password@localhost/app" not in payload
    assert "password=super-secret" not in payload
    assert '"data":' not in payload


def test_adapter_summarizes_healing_and_governance_without_sql_payload():
    adapter = PipelineEventAdapter(request_id="req-heal")
    adapter.consume({
        "type": "healing_success",
        "healed_sql": "SELECT id FROM t",
        "attempts": 2,
    })
    adapter.consume({
        "type": "sql_governance",
        "phase": "healed_final",
        "allowed": False,
        "violations": [{"code": "max_join"}],
    })
    adapter.consume({
        "type": "error",
        "message": "query failed at postgresql://db.example/sales",
        "error_code": "blocked",
    })
    invocation = adapter.to_invocation()

    assert invocation.final_sql == "SELECT id FROM t"
    assert invocation.error_code == "blocked"
    assert "postgresql://db.example/sales" not in invocation.error_message
    assert invocation.metadata["event_types"] == ["error", "healing_success", "sql_governance"]
    assert [record.stage for record in invocation.events] == ["healing", "governance", "error"]
    assert invocation.events[0].output_summary["sql_signature"]
    assert "SELECT id FROM t" not in invocation.events[0].model_dump_json()
    assert invocation.events[1].output_summary["allowed"] is False


def test_adapter_accepts_final_sentinel_shape_and_error_result():
    class _Final:
        def __init__(self, value):
            self.value = value

    adapter = PipelineEventAdapter(request_id="req-final")
    result = QueryResult(
        sql_query="SELECT 1",
        results=[],
        ai_response="error",
        error_message="database unavailable",
    )
    adapter.consume(_Final(result))
    invocation = adapter.to_invocation()

    assert invocation.final_sql == "SELECT 1"
    assert invocation.error_code == "pipeline_error"
    assert invocation.events[-1].status == "error"
    assert invocation.metadata["row_count"] == 0


def test_adapter_keeps_bounded_followup_reason_for_evaluation_diagnostics():
    adapter = PipelineEventAdapter(request_id="req-followup")
    adapter.consume({
        "type": "followup_questions",
        "message": "Off topic question: " + ("x" * 1000),
    })
    invocation = adapter.to_invocation()
    summary = invocation.events[0].output_summary
    assert summary["message"].startswith("Off topic question:")
    assert len(summary["message"]) <= 512


def test_adapter_preserves_only_allow_listed_error_diagnostics():
    adapter = PipelineEventAdapter(request_id="req-error")
    adapter.consume({
        "type": "error",
        "error_code": "response_format_failed",
        "message": "Unable to format query response",
        "cause_type": "ModelRateLimitError",
        "provider_code": "model_rate_limited",
        "status_code": 429,
        "retryable": True,
        "raw_exception": "api_key=secret https://provider.example",
    })

    summary = adapter.to_invocation().events[0].output_summary
    assert summary["cause_type"] == "ModelRateLimitError"
    assert summary["provider_code"] == "model_rate_limited"
    assert summary["status_code"] == 429
    assert summary["retryable"] is True
    assert "raw_exception" not in summary
    assert "secret" not in repr(summary)


def test_advisory_semantic_repair_code_does_not_fail_successful_invocation():
    adapter = PipelineEventAdapter(request_id="req-repair-observe")
    adapter.consume({
        "type": "semantic_repair",
        "stage": "semantic_repair",
        "status": "failed",
        "reason": "repair_call_or_format_failed",
        "error_code": "semantic_repair_failed",
    })
    adapter.consume({
        "type": "sql_query",
        "sql_query": "SELECT 1",
    })
    adapter.consume({
        "type": "query_result",
        "data": [{"value": 1}],
    })
    adapter.consume_final(QueryResult(
        sql_query="SELECT 1",
        results=[{"value": 1}],
        ai_response="ok",
    ))

    invocation = adapter.to_invocation()

    assert invocation.error_code is None
    assert invocation.error_message is None
    assert invocation.final_sql == "SELECT 1"
    repair_record = next(
        record for record in invocation.events if record.stage == "semantic_repair"
    )
    assert repair_record.error_code == "semantic_repair_failed"


def test_adapter_and_report_keep_semantic_repair_safe_diagnostics():
    adapter = PipelineEventAdapter(request_id="req-repair-diagnostics")
    adapter.consume({
        "type": "semantic_repair",
        "stage": "semantic_repair",
        "status": "failed",
        "reason": "repair_call_or_format_failed",
        "error_code": "semantic_repair_failed",
        "cause_type": "ModelTimeoutError",
        "provider_code": "model_timeout",
        "status_code": 504,
        "retryable": False,
        "attempts": 2,
        "reason_detail": "Semantic repair response failed JSON schema validation",
        "raw_response": "api_key=must-not-leak",
    })
    invocation = adapter.to_invocation()
    summary = invocation.events[0].output_summary

    assert summary["cause_type"] == "ModelTimeoutError"
    assert summary["provider_code"] == "model_timeout"
    assert summary["status_code"] == 504
    assert summary["retryable"] is False
    assert summary["attempts"] == 2
    assert "JSON schema validation" in summary["reason_detail"]
    assert "raw_response" not in summary
    assert "must-not-leak" not in invocation.model_dump_json()


def test_adapter_counts_analysis_fallback_without_retaining_sql():
    adapter = PipelineEventAdapter(request_id="req-fallback")
    adapter.consume({
        "type": "analysis_fallback",
        "stage": "analysis",
        "reason": "analysis_error",
        "method": "deterministic_probe",
        "attempts": 2,
        "sql_signature": "opaque-signature",
        "deterministic_probe": True,
        "sql_query": "SELECT id FROM orders",
    })

    invocation = adapter.to_invocation()
    summary = invocation.events[0].output_summary
    assert invocation.metadata["analysis_fallback_count"] == 1
    assert summary["method"] == "deterministic_probe"
    assert summary["deterministic_probe"] is True
    assert summary["sql_signature"] == "opaque-signature"
    assert "SELECT id FROM orders" not in invocation.model_dump_json()


def test_adapter_summarizes_schema_fallback_without_provider_details():
    adapter = PipelineEventAdapter(request_id="req-schema-fallback")
    adapter.consume({
        "type": "schema_fallback",
        "stage": "schema_retrieval",
        "reason": "provider_error",
        "method": "database_metadata",
        "status": "success",
        "table_count": 2,
        "column_count": 5,
        "truncated": True,
        "connection_url": "mysql://user:secret@host/db",
    })

    invocation = adapter.to_invocation()
    summary = invocation.events[0].output_summary
    assert invocation.metadata["schema_fallback_count"] == 1
    assert invocation.metadata["event_types"] == ["schema_fallback"]
    assert summary == {
        "reason": "provider_error",
        "method": "database_metadata",
        "status": "success",
        "table_count": 2,
        "column_count": 5,
        "truncated": True,
        "request_id": "req-schema-fallback",
    }
    assert "secret" not in invocation.model_dump_json()


def test_adapter_materializes_query_stage_timings_into_trace():
    result = QueryResult(
        sql_query="SELECT 1",
        results=[],
        ai_response="ok",
        metadata=QueryMetadata(
            stage_timings={
                "analysis": 12.5,
                "analysis#2": 20.0,
                "schema_retrieval": 0.0,
                "invalid": "not-a-duration",
            },
        ),
    )

    invocation = adapt_pipeline_events([], result)
    stage_records = [
        record for record in invocation.events
        if record.stage != "final_result"
    ]
    assert [record.stage for record in stage_records] == [
        "analysis", "analysis#2", "schema_retrieval", "invalid",
    ]
    assert [record.duration_ms for record in stage_records] == [12.5, 20.0, 0.0, 0.0]


def test_adapter_keeps_explicit_stage_completed_duration():
    adapter = PipelineEventAdapter(request_id="req-stage")
    adapter.consume({
        "type": "stage_completed",
        "stage": "analysis",
        "status": "success",
        "duration_ms": "8.25",
    })

    record = adapter.to_invocation().events[0]
    assert record.stage == "analysis"
    assert record.duration_ms == 8.25


def test_adapter_preserves_declared_stage_and_reliability_metadata():
    adapter = PipelineEventAdapter(request_id="req-stage-metadata")
    adapter.consume({
        "type": "stage_completed",
        "stage": "response",
        "status": "timed_out",
        "duration_ms": 8.25,
        "retry_count": 1,
        "timeout_count": 1,
        # The free-form message intentionally mentions SQL; the declared
        # stage remains authoritative for aggregation.
        "message": "SQL response formatting timed out",
    })

    record = adapter.to_invocation().events[0]
    assert record.stage == "response"
    assert record.duration_ms == 8.25
    assert record.output_summary["retry_count"] == 1
    assert record.output_summary["timeout_count"] == 1


def test_adapter_normalizes_schema_reexploration_table_count_aliases():
    adapter = PipelineEventAdapter(request_id="req-replan")
    adapter.consume({
        "type": "schema_reexploration",
        "round": 1,
        "num_new_tables": 2,
    })
    summary = adapter.to_invocation().events[0].output_summary
    assert summary["num_new_tables"] == 2
    assert summary["new_table_count"] == 2


def test_adapter_preserves_bounded_schema_pruning_diagnostics():
    adapter = PipelineEventAdapter(request_id="req-pruning")
    adapter.consume({
        "type": "schema_reexploration",
        "stage": "schema_reexploration",
        "source": "rewrite_retrieval",
        "pruning_requested_count": "8",
        "pruning_accepted_count": 2,
        "pruning_accepted_table_names": [
            "audit_log", "events",
            "SELECT password=secret FROM users",
        ],
        "retained_original_table_names": [
            "orders", "customers", "mysql://user:secret@example.invalid/db",
        ],
        "prompt": "must not be retained",
    })

    invocation = adapter.to_invocation()
    summary = invocation.events[0].output_summary

    assert summary["pruning_requested_count"] == 8
    assert summary["pruning_accepted_count"] == 2
    assert summary["pruning_accepted_table_names"] == ["audit_log", "events"]
    assert summary["retained_original_table_names"] == ["orders", "customers"]
    assert "must not be retained" not in invocation.model_dump_json()
    assert "password=secret" not in invocation.model_dump_json()
    assert "example.invalid" not in invocation.model_dump_json()


def test_adapter_preserves_bounded_schema_rounds_and_sources_without_payloads():
    adapter = PipelineEventAdapter(request_id="req-schema-rounds")
    adapter.consume({
        "type": "schema_retrieval",
        "stage": "schema_retrieval",
        "payload": {
            "source": "initial_schema",
            "returned_table_names": ["orders", "customers"],
            "final_schema_table_names": ["orders", "customers"],
            "returned_table_count": 2,
            "prompt": "Do not copy this prompt",
        },
    })
    adapter.consume({
        "type": "schema_reexploration",
        "stage": "schema_reexploration",
        "source": "rewrite_retrieval",
        "reason": "no_new_tables",
        "round": 1,
        "returned_table_names": ["orders", "customers"],
        "new_table_names": ["SELECT password=secret FROM users", "order_items"],
    })
    adapter.consume({
        "type": "schema_reexploration",
        "stage": "schema_reexploration",
        "source": "neighbor",
        "reason": "neighbor_no_new_tables",
        "round": 1,
        "neighbor_fallback_attempted": True,
        "neighbor_fallback_used": False,
    })
    adapter.consume({
        "type": "analysis_fallback",
        "stage": "analysis",
        "source": "fallback",
        "reason": "max_rounds_exhausted",
        "method": "deterministic_probe",
        "deterministic_probe": True,
        "sql_query": "SELECT password FROM users",
    })
    invocation = adapter.to_invocation()

    schema = invocation.events[0].output_summary
    assert schema["source"] == "initial_schema"
    assert schema["returned_table_names"] == ["orders", "customers"]
    assert schema["final_schema_table_names"] == ["orders", "customers"]
    replan = invocation.events[1].output_summary
    assert replan["source"] == "rewrite_retrieval"
    assert replan["reason"] == "no_new_tables"
    assert replan["new_table_names"] == ["order_items"]
    assert "password=secret" not in invocation.model_dump_json()
    assert "Do not copy this prompt" not in invocation.model_dump_json()
    assert invocation.metadata["trace_diagnosis"]["primary_category"] == "deterministic probe"
    assert "neighbor_no_new_tables" in invocation.metadata["trace_diagnosis"]["reasons"]


def test_adapter_caps_table_name_lists_and_rejects_prompt_like_names():
    adapter = PipelineEventAdapter(request_id="req-table-bound")
    adapter.consume({
        "type": "schema_retrieval",
        "source": "initial_schema",
        "returned_table_names": [
            *[f"table_{index}" for index in range(40)],
            "List every table and explain the schema in detail",
            "mysql://user:secret@example.invalid/db",
        ],
    })
    summary = adapter.to_invocation().events[0].output_summary

    assert len(summary["returned_table_names"]) <= 24
    assert summary["returned_table_names_truncated"] is True
    assert all("explain" not in name for name in summary["returned_table_names"])
    assert all("secret" not in name for name in summary["returned_table_names"])


def test_adapter_keeps_termination_reason_from_sql_query_event():
    adapter = PipelineEventAdapter(request_id="req-termination")
    adapter.consume({
        "type": "sql_query",
        "stage": "analysis",
        "termination_reason": "no_rewrite_descriptions",
        "replanning_rounds": 0,
    })
    invocation = adapter.to_invocation()

    summary = invocation.events[0].output_summary
    assert summary["termination_reason"] == "no_rewrite_descriptions"
    assert summary["reason"] == "no_rewrite_descriptions"
    assert invocation.metadata["trace_diagnosis"]["categories"] == [
        "retrieval quality/convergence failure",
    ]


def test_adapter_keeps_initial_schema_on_reasoning_step_without_new_sse_event():
    adapter = PipelineEventAdapter(request_id="req-golden-schema")
    adapter.consume({
        "type": "reasoning_step",
        "message": "Step 1c: Retrieved 2 relevant schema table(s)",
        "payload": {
            "source": "initial_schema",
            "returned_table_names": ["orders", "customers"],
            "final_schema_table_names": ["orders", "customers"],
            "prompt": "never retain this prompt",
        },
    })

    invocation = adapter.to_invocation()
    record = invocation.events[0]

    assert record.stage == "schema_retrieval"
    assert record.output_summary["source"] == "initial_schema"
    assert record.output_summary["returned_table_names"] == ["orders", "customers"]
    assert record.output_summary["final_schema_table_names"] == ["orders", "customers"]
    assert "never retain this prompt" not in invocation.model_dump_json()


def test_schema_fallback_is_technical_failure_even_when_recovered():
    adapter = PipelineEventAdapter(request_id="req-recovered-fallback")
    adapter.consume({
        "type": "schema_fallback",
        "stage": "schema_retrieval",
        "reason": "empty_result",
        "method": "database_metadata",
        "status": "success",
        "table_count": 8,
    })

    invocation = adapter.to_invocation()
    diagnosis = invocation.metadata["trace_diagnosis"]

    assert diagnosis["primary_category"] == "retrieval technical failure"
    assert diagnosis["recovered"] is True
    assert diagnosis["recovery_status"] == "recovered"
    assert "recovery=recovered" in diagnosis["summary"]


def test_schema_reasoning_step_duration_is_materialized_on_trace_record():
    adapter = PipelineEventAdapter(request_id="req-schema-duration")
    adapter.consume({
        "type": "reasoning_step",
        "message": "Step 1c: Retrieved schema",
        "payload": {
            "stage": "schema_retrieval",
            "duration_ms": 1234.5,
            "source": "initial_schema",
            "returned_table_names": ["orders"],
        },
    })

    record = adapter.to_invocation().events[0]

    assert record.stage == "schema_retrieval"
    assert record.duration_ms == 1234.5
