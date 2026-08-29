"""Contract tests for Pipeline V2 analysis/replanning and governance stages."""

import asyncio

import pytest

from api.observability import create_execution_context
from api.pipeline_v2 import (
    AnalysisAndReplanStage,
    BufferedDeliveryEventSink,
    DatabaseContext,
    PipelineState,
    QueryInput,
    SqlCandidate,
    SqlGovernanceStage,
    StageResult,
)
from api.pipeline_v2.stages.governance import _mysql_ratio_precision_sql


def make_state(*, sql_candidate=None, business_terminal="none"):
    query = QueryInput(
        request_id="request-analysis",
        user_id="user-1",
        graph_id="sales",
        question="show orders",
        chat_history=("previous",),
    )
    return PipelineState(
        query,
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "postgresql", "conn_ref", dialect="postgresql",
            db_description="sales database",
        ),
        raw_schema_tables=(
            ["orders", "Orders", "[]", [{"columnName": "id"}]],
        ),
        sql_candidate=sql_candidate,
        business_terminal=business_terminal,
    )


def context():
    return create_execution_context("user-1", "sales", request_id="request-analysis")


class OneShotAnalyzer:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    async def get_analysis(self, question, tables, db_description, **kwargs):
        self.calls.append((question, tables, db_description, kwargs))
        return dict(self.answer)


def valid_answer(**changes):
    result = {
        "is_sql_translatable": True,
        "sql_query": "SELECT id FROM orders",
        "confidence": 80,
        "missing_information": [],
        "ambiguities": [],
        "explanation": "read orders",
        "table_descriptions": [],
        "column_descriptions": [],
    }
    result.update(changes)
    return result


async def test_analysis_zero_round_emits_one_sql_event_and_hides_sql_in_state():
    analyzer = OneShotAnalyzer(valid_answer())
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        analyzer, max_rounds=0, delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.sql_candidate.sql == "SELECT id FROM orders"
    assert result.value.business_terminal == "none"
    assert [event.type for event in sink.events] == ["sql_query"]
    assert sink.events[0].payload["data"] == "SELECT id FROM orders"
    serialized = repr(result.value) + str(result.value.to_dict())
    assert "SELECT id FROM orders" not in serialized
    assert result.value.to_dict()["analysis_result"]["sql_signature"]


async def test_analysis_replanning_emits_rounds_then_one_final_sql():
    analyzer = OneShotAnalyzer(valid_answer(
        is_sql_translatable=False,
        sql_query="",
        table_descriptions=["Table storing shipments"],
    ))
    answers = [
        valid_answer(
            is_sql_translatable=False,
            sql_query="",
            table_descriptions=["Table storing shipments"],
        ),
        valid_answer(sql_query="SELECT id FROM shipments"),
    ]
    analyzer.answer = answers[0]
    analyzer.get_analysis = self_get_analysis(analyzer, answers)
    remembered = []

    def remember_failed_analysis(answer):
        remembered.append(answer)

    analyzer.remember_failed_analysis = remember_failed_analysis

    async def find(graph_id, queries_history, db_description, descriptions):
        assert graph_id == "user-1_sales"
        assert queries_history[-1] == "show orders"
        assert descriptions["tables"] == ["Table storing shipments"]
        return [["shipments", "Shipments", "[]", []]]

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        analyzer, find, max_rounds=2, delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.replanning_rounds == 1
    assert result.value.supplementary_tables == ("shipments",)
    assert result.value.sql_candidate.sql == "SELECT id FROM shipments"
    assert len(remembered) == 1
    assert [event.type for event in sink.events] == [
        "schema_reexploration", "sql_query",
    ]


def self_get_analysis(analyzer, answers):
    async def get_analysis(*_args, **_kwargs):
        return dict(answers.pop(0))
    return get_analysis


async def test_analysis_untranslatable_returns_success_terminal_followup():
    answer = valid_answer(
        is_sql_translatable=False,
        sql_query="",
        table_descriptions=[],
        column_descriptions=[],
        missing_information=["date range"],
    )
    analyzer = OneShotAnalyzer(answer)

    async def followup(user_question, analysis_result):
        assert user_question == "show orders"
        assert analysis_result["is_sql_translatable"] is False
        return "Which date range should I use?"

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        analyzer, followup_generator=followup, delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.business_terminal == "followup"
    assert result.value.sql_candidate is None
    assert [event.type for event in sink.events] == [
        "sql_query", "followup_questions",
    ]
    assert sink.events[-1].final_response is True


async def test_analysis_timeout_is_stable_and_does_not_publish_sql():
    async def slow(*_args, **_kwargs):
        await asyncio.sleep(1)

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        slow, timeout_seconds=0.01, delivery_sink=sink,
    ).run(context(), make_state())
    assert result.status == "timed_out"
    assert result.error.code == "analysis_timeout"
    assert [event.type for event in sink.events] == ["error"]
    assert "SELECT" not in repr(result.error)


def candidate(sql="SELECT id FROM orders", dialect="postgresql"):
    return SqlCandidate(sql=sql, dialect=dialect, confidence=0.8)


def test_mysql_ratio_precision_casts_count_and_guards_sum_denominator():
    normalized = _mysql_ratio_precision_sql(
        "SELECT COUNT(*) / SUM(amount) AS ratio FROM orders",
        dialect="mysql",
        ratio_requested=True,
    )
    assert normalized == (
        "SELECT CAST(COUNT(*) AS DOUBLE) / NULLIF(SUM(amount), 0) AS ratio FROM orders"
    )


def test_mysql_ratio_precision_does_not_touch_ordinary_integer_arithmetic():
    normalized = _mysql_ratio_precision_sql(
        "SELECT quantity / price FROM orders",
        dialect="mysql",
        ratio_requested=True,
    )
    assert normalized is None


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
async def test_governance_observe_is_safe_and_supports_three_dialects(dialect):
    calls = []

    def evaluator(sql, database_type, phase="generated", policy=None):
        calls.append((sql, database_type, phase, policy))
        return {
            "enabled": True,
            "mode": "observe",
            "phase": phase,
            "status": "observed",
            "allowed": True,
            "inspection": {"signature": "sig", "core_signature": "core"},
            "violations": [{"code": "sql_too_long"}],
        }

    state = make_state(sql_candidate=candidate(dialect=dialect)).evolve(
        database_context=DatabaseContext(
            "sales", dialect, "conn_ref", dialect=dialect,
        ),
    )
    sink = BufferedDeliveryEventSink()
    result = await SqlGovernanceStage(evaluator, delivery_sink=sink).run(context(), state)
    assert result.status == "success"
    assert result.value.governance_summary["status"] == "observed"
    assert result.value.business_terminal == "none"
    assert calls[0][1] == dialect
    assert [event.type for event in sink.events] == ["sql_governance"]
    assert "SELECT" not in str(sink.events[0].payload)
    assert sink.events[0].payload["inspection"]["signature"] == "sig"
    assert "parse_error" not in sink.events[0].payload["inspection"]
    assert "SELECT id FROM orders" not in str(result.value.to_dict())


async def test_governance_event_uses_strict_p0_allowlist_and_drops_sql_fields():
    def evaluator(*_args, **_kwargs):
        return {
            "enabled": True,
            "mode": "observe",
            "phase": "generated",
            "status": "observed",
            "allowed": True,
            "stable_error_code": None,
            "inspection": {
                "signature": "sig",
                "core_signature": "core",
                "parse_error": "SELECT secret FROM orders",
                "sql": "SELECT secret FROM orders",
            },
            "violations": [{"code": "warning", "message": "safe"}],
            "sql": "SELECT secret FROM orders",
            "private_driver_detail": "password=should-not-appear",
        }

    sink = BufferedDeliveryEventSink()
    result = await SqlGovernanceStage(
        evaluator, delivery_sink=sink,
    ).run(context(), make_state(sql_candidate=candidate()))
    assert result.status == "success"
    payload = sink.events[0].payload
    assert "sql" not in payload
    assert "private_driver_detail" not in payload
    assert "parse_error" not in payload["inspection"]
    assert "SELECT" not in str(payload)
    assert set(payload).issubset({
        "enabled", "mode", "phase", "status", "allowed", "stable_error_code",
        "inspection", "violations", "signature", "core_signature",
        "violation_codes", "error_code",
    })


async def test_governance_enforce_rejection_is_terminal_without_sql_event_payload():
    def evaluator(*_args, **_kwargs):
        return {
            "enabled": True,
            "mode": "enforce",
            "status": "rejected",
            "allowed": False,
            "stable_error_code": "sql_too_long",
            "inspection": {"signature": "sig", "core_signature": "core"},
            "violations": [{"code": "sql_too_long"}],
        }

    sink = BufferedDeliveryEventSink()
    result = await SqlGovernanceStage(evaluator, delivery_sink=sink).run(
        context(), make_state(sql_candidate=candidate()),
    )
    assert result.status == "success"
    assert result.value.business_terminal == "governance_rejected"
    assert [event.type for event in sink.events] == ["sql_governance", "error"]
    assert sink.events[0].payload["signature"] == "sig"
    assert "SELECT" not in str(sink.events[0].payload)
    assert sink.events[1].payload["error_code"] == "sql_too_long"


async def test_governance_auto_quote_demo_write_and_confirmation_contracts():
    class Adapter:
        def auto_quote(self, sql, known_tables):
            assert "orders" in known_tables
            return 'DELETE FROM "orders"', True

        def classify_destructive(self, sql):
            assert '"orders"' in sql
            return "DELETE", True

    def allowed(*_args, **_kwargs):
        return {
            "enabled": False, "mode": "observe", "status": "disabled", "allowed": True,
            "inspection": {"signature": "sig", "core_signature": "core"},
        }

    demo_sink = BufferedDeliveryEventSink()
    demo_result = await SqlGovernanceStage(
        allowed, dialect_adapter=Adapter(), demo_detector=lambda _graph: True,
        delivery_sink=demo_sink,
    ).run(context(), make_state(sql_candidate=candidate("DELETE FROM orders")))
    assert demo_result.value.business_terminal == "demo_write_blocked"
    assert demo_result.value.is_destructive is True
    assert demo_result.value.operation_type == "DELETE"
    assert [event.type for event in demo_sink.events] == ["error"]
    assert demo_sink.events[0].payload["error_code"] == "demo_write_blocked"

    confirmation_sink = BufferedDeliveryEventSink()
    confirmation_result = await SqlGovernanceStage(
        allowed, dialect_adapter=Adapter(), demo_detector=lambda _graph: False,
        delivery_sink=confirmation_sink,
    ).run(context(), make_state(sql_candidate=candidate("DELETE FROM orders")))
    assert confirmation_result.value.business_terminal == "confirmation"
    assert confirmation_result.value.requires_confirmation is True
    assert [event.type for event in confirmation_sink.events] == [
        "destructive_confirmation",
    ]
    assert confirmation_sink.events[0].payload["sql_query"] == 'DELETE FROM "orders"'
    assert "DELETE FROM" not in str(confirmation_result.value.to_dict())


async def test_governance_skips_existing_business_terminal_without_evaluation():
    called = []

    def evaluator(*_args, **_kwargs):
        called.append(True)
        return {"enabled": True, "allowed": False}

    result = await SqlGovernanceStage(evaluator).run(
        context(), make_state(sql_candidate=candidate(), business_terminal="followup"),
    )
    assert result.status == "skipped"
    assert called == []
