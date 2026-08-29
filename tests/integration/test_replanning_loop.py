"""动态重新规划循环的集成测试（docs/05 §5.2-5.4）。

这些测试模拟了 LLM 智能体和存储，从而在不使用真实 LLM、Neo4j 或 Chroma
的情况下，演练循环的四种退出条件以及 ``schema_reexploration`` 事件 /
元数据契约。
"""

import asyncio
from collections import deque
from types import SimpleNamespace

import pytest

from api.core import text2sql


def _row(name, desc="d"):
    return [name, desc, "Foreign keys: []", []]


class FakeAnalysisAgent:
    answers = deque()
    remembered = []

    def __init__(self, *args, **kwargs):
        pass

    async def get_analysis(self, *args, **kwargs):
        return self.answers.popleft()

    def remember_failed_analysis(self, analysis):
        self.remembered.append(analysis)


class FakeRelevancyAgent:
    def __init__(self, *args, **kwargs):
        pass

    async def get_answer(self, *args, **kwargs):
        return {"status": "On-topic", "reason": "", "suggestions": []}


class FakeFollowUpAgent:
    def __init__(self, *args, **kwargs):
        pass

    async def generate_follow_up_question(self, *args, **kwargs):
        return "Could you clarify?"


class FakeLoader:
    @staticmethod
    def is_schema_modifying_query(sql_query):
        return False, ""

    @staticmethod
    def execute_sql_query(sql_query, db_url):
        return []

    @staticmethod
    async def refresh_graph_schema(graph_id, db_url, db=None):
        return True, "ok"


def _chat():
    return SimpleNamespace(
        chat=["q"], result=[], instructions=None, custom_api_key=None,
        custom_model=None, use_user_rules=True, use_memory=False,
    )


async def _collect(gen):
    events, final = [], None
    async for event in gen:
        if isinstance(event, text2sql._Final):
            final = event.value
        else:
            events.append(event)
    return events, final


@pytest.fixture
def patch_pipeline(monkeypatch):
    async def fake_find(graph_id, queries_history, db_description=None, db=None,
                        descriptions=None, top_k=None):
        if descriptions is not None:
            return FakeAnalysisAgent.find_side_effect()
        return FakeAnalysisAgent.initial_tables

    async def fake_db_desc(graph_id, db=None):
        return ("e-commerce", "postgresql://localhost/db")

    async def fake_user_rules(graph_id, db=None):
        return ""

    async def fake_format_ai_response(*args, **kwargs):
        return "answer"

    monkeypatch.setattr(text2sql, "find", fake_find)
    monkeypatch.setattr(text2sql, "get_db_description", fake_db_desc)
    monkeypatch.setattr(text2sql, "get_user_rules", fake_user_rules)
    monkeypatch.setattr(text2sql, "get_database_type_and_loader",
                        lambda url: ("postgresql", FakeLoader))
    monkeypatch.setattr(text2sql, "AnalysisAgent", FakeAnalysisAgent)
    monkeypatch.setattr(text2sql, "RelevancyAgent", FakeRelevancyAgent)
    monkeypatch.setattr(text2sql, "FollowUpAgent", FakeFollowUpAgent)
    monkeypatch.setattr(text2sql, "format_ai_response", fake_format_ai_response)
    # This module exercises the legacy replanning generator explicitly; local
    # developer rollout flags must not silently redirect it through V2.
    monkeypatch.setattr(text2sql.Config, "PIPELINE_V2_ENABLED", False)
    # Keep this legacy contract independent of the local best-effort rollout
    # flag as well; its fake schema rows intentionally omit columns.
    monkeypatch.setattr(text2sql.Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False)
    monkeypatch.setattr(text2sql.Config, "METRICS_ENABLED", False)
    yield


@pytest.mark.integration
async def test_one_round_success(patch_pipeline):
    FakeAnalysisAgent.answers = deque([
        {"is_sql_translatable": False, "sql_query": "", "confidence": 0.5,
         "table_descriptions": ["shipments"], "column_descriptions": [],
         "missing_information": [], "ambiguities": [], "explanation": ""},
        {"is_sql_translatable": True, "sql_query": "SELECT 1", "confidence": 0.9,
         "table_descriptions": [], "column_descriptions": [],
         "missing_information": [], "ambiguities": [], "explanation": ""},
    ])
    FakeAnalysisAgent.initial_tables = [_row("orders")]
    FakeAnalysisAgent.find_side_effect = lambda: [_row("shipments")]

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    rex = [e for e in events if e["type"] == "schema_reexploration"]
    assert len(rex) == 1
    assert rex[0]["round"] == 1
    assert rex[0]["num_new_tables"] == 1
    assert rex[0]["new_tables"] == ["shipments"]

    sql_events = [e for e in events if e["type"] == "sql_query"]
    assert len(sql_events) == 1  # 恰好发出一次，且为最终值

    assert final.metadata.replanning_rounds == 1
    assert final.metadata.supplementary_tables == ["shipments"]
    assert final.is_valid is True
    # 失败轮次的摘要被写回以便复用（L3）
    assert len(FakeAnalysisAgent.remembered) == 1


@pytest.mark.integration
async def test_no_new_tables_short_circuit(patch_pipeline):
    FakeAnalysisAgent.answers = deque([
        {"is_sql_translatable": False, "sql_query": "", "confidence": 0.5,
         "table_descriptions": ["shipments"], "column_descriptions": [],
         "missing_information": [], "ambiguities": [], "explanation": ""},
    ])
    FakeAnalysisAgent.initial_tables = [_row("orders")]
    FakeAnalysisAgent.find_side_effect = lambda: []

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    rex = [e for e in events if e["type"] == "schema_reexploration"]
    assert len(rex) == 1
    assert rex[0]["num_new_tables"] == 0
    # 转去 FollowUpAgent，而不是执行
    assert any(e["type"] == "followup_questions" for e in events)
    assert final.metadata.replanning_rounds == 0
    assert final.metadata.supplementary_tables == []


@pytest.mark.integration
async def test_round_limit_exhaustion(patch_pipeline):
    """退出条件 ④：在 SCHEMA_REEXPLORATION_ROUNDS 次重新搜索后仍不可转换 → FollowUp。"""
    from api.config import Config

    max_rounds = Config.SCHEMA_REEXPLORATION_ROUNDS
    # 初始一次 + 每次重新搜索一次，全部不可转换且带描述
    answers = [{
        "is_sql_translatable": False, "sql_query": "", "confidence": 0.5,
        "table_descriptions": [f"table_{i}"], "column_descriptions": [],
        "missing_information": [], "ambiguities": [], "explanation": "",
    } for i in range(max_rounds + 1)]
    FakeAnalysisAgent.answers = deque(answers)
    FakeAnalysisAgent.initial_tables = [_row("orders")]

    new_tables = iter([f"supp_{i}" for i in range(max_rounds)])
    FakeAnalysisAgent.find_side_effect = lambda: [_row(next(new_tables))]

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    rex = [e for e in events if e["type"] == "schema_reexploration"]
    assert len(rex) == max_rounds  # 3 次重新搜索
    assert any(e["type"] == "followup_questions" for e in events)
    assert final.metadata.replanning_rounds == max_rounds
    assert len(final.metadata.supplementary_tables) == max_rounds


@pytest.mark.integration
async def test_empty_descriptions_short_circuit(patch_pipeline):
    FakeAnalysisAgent.answers = deque([
        {"is_sql_translatable": False, "sql_query": "", "confidence": 0.5,
         "table_descriptions": [], "column_descriptions": [],
         "missing_information": ["User identification required"],
         "ambiguities": [], "explanation": ""},
    ])
    FakeAnalysisAgent.initial_tables = [_row("orders")]
    FakeAnalysisAgent.find_side_effect = lambda: []

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    # 非 schema 失败 → 完全不进行重新探查
    assert not any(e["type"] == "schema_reexploration" for e in events)
    assert any(e["type"] == "followup_questions" for e in events)
    assert final.metadata.replanning_rounds == 0


@pytest.mark.integration
async def test_relevancy_failure_fails_open_to_sql_analysis(patch_pipeline, monkeypatch):
    class FailingRelevancyAgent:
        def __init__(self, *args, **kwargs):
            pass

        async def get_answer(self, *args, **kwargs):
            raise TimeoutError("provider queue timeout")

    monkeypatch.setattr(text2sql, "RelevancyAgent", FailingRelevancyAgent)
    FakeAnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 1",
        "confidence": 0.9,
        "table_descriptions": [],
        "column_descriptions": [],
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    FakeAnalysisAgent.initial_tables = [_row("orders")]
    FakeAnalysisAgent.find_side_effect = lambda: []

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    assert not any(event["type"] == "error" for event in events)
    assert any(
        event["type"] == "reasoning_step"
        and "continuing with SQL analysis" in event["message"]
        for event in events
    )
    assert final.is_valid is True
    assert final.sql_query == "SELECT 1"


@pytest.mark.integration
async def test_hanging_relevancy_emits_step_1b_after_hard_timeout(
    patch_pipeline, monkeypatch,
):
    class HangingRelevancyAgent:
        def __init__(self, *args, **kwargs):
            pass

        async def get_answer(self, *args, **kwargs):
            await asyncio.Event().wait()

    monkeypatch.setattr(text2sql, "RelevancyAgent", HangingRelevancyAgent)
    monkeypatch.setattr(text2sql.Config, "RELEVANCY_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(text2sql, "model_retry_budget_seconds", lambda _timeout: 0.0)
    FakeAnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 1",
        "confidence": 0.9,
        "table_descriptions": [],
        "column_descriptions": [],
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    FakeAnalysisAgent.initial_tables = [_row("orders")]
    FakeAnalysisAgent.find_side_effect = lambda: []

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    assert any(
        event["type"] == "reasoning_step"
        and event["message"].startswith("Step 1b:")
        for event in events
    )
    assert not any(event["type"] == "error" for event in events)
    assert final.is_valid is True
    assert final.sql_query == "SELECT 1"


@pytest.mark.integration
async def test_legacy_analysis_exception_uses_opt_in_best_effort_sql(
    patch_pipeline, monkeypatch,
):
    class FailingAnalysisAgent:
        def __init__(self, *args, **kwargs):
            pass

        async def get_analysis(self, *_args, **_kwargs):
            raise ValueError("synthetic response parse failure")

    class FakeBestEffortGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def generate(self, request):
            assert request.known_tables == ("orders",)
            return {
                "sql_query": "SELECT id FROM orders",
                "method": "model",
                "attempts": 1,
            }

    monkeypatch.setattr(text2sql, "AnalysisAgent", FailingAnalysisAgent)
    monkeypatch.setattr(text2sql, "BestEffortSqlGenerator", FakeBestEffortGenerator)
    monkeypatch.setattr(text2sql.Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", True)
    FakeAnalysisAgent.initial_tables = [[
        "orders", "Orders", "Foreign keys: []",
        [{"columnName": "id", "keyType": "PRIMARY KEY"}],
    ]]

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    fallback_event = next(event for event in events if event["type"] == "analysis_fallback")
    assert fallback_event["method"] == "model"
    assert fallback_event["reason"] == "analysis_error"
    assert "sql_query" not in fallback_event
    assert not any(event["type"] == "followup_questions" for event in events)
    assert final.is_valid is True
    assert final.sql_query == "SELECT id FROM orders"


@pytest.mark.integration
async def test_legacy_schema_exception_uses_opt_in_real_metadata_fallback(
    patch_pipeline, monkeypatch,
):
    class FailingSchemaFallbackAnalysis:
        def __init__(self, *args, **kwargs):
            pass

        async def get_analysis(self, *_args, **_kwargs):
            return {
                "is_sql_translatable": True,
                "sql_query": "SELECT id FROM orders",
                "confidence": 0.8,
                "table_descriptions": [],
                "column_descriptions": [],
                "missing_information": [],
                "ambiguities": [],
                "explanation": "orders",
            }

    async def failing_find(*_args, **_kwargs):
        raise TimeoutError("embedding provider timed out")

    async def metadata_fallback(*_args, **_kwargs):
        from api.retrieval.schema_fallback import SchemaFallbackResult

        return SchemaFallbackResult(([
            "orders", "Orders", "Foreign keys: []",
            [{"columnName": "id", "keyType": "PRIMARY KEY"}],
        ],))

    monkeypatch.setattr(text2sql, "AnalysisAgent", FailingSchemaFallbackAnalysis)
    monkeypatch.setattr(text2sql, "find", failing_find)
    monkeypatch.setattr(text2sql, "fetch_schema_from_loader", metadata_fallback)
    monkeypatch.setattr(text2sql.Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", True)

    events, final = await _collect(text2sql.run_query("u", "g", _chat()))

    fallback_event = next(event for event in events if event["type"] == "schema_fallback")
    assert fallback_event["reason"] == "provider_error"
    assert fallback_event["table_count"] == 1
    assert "sql_query" not in fallback_event
    assert final.is_valid is True
    assert final.sql_query == "SELECT id FROM orders"


@pytest.mark.integration
async def test_v2_pruning_replan_passes_retained_schema_and_new_table():
    """Accepted soft pruning frees a slot without hiding the fresh anchor."""

    from api.observability import create_execution_context
    from api.pipeline_v2 import (
        AnalysisAndReplanStage,
        BufferedDeliveryEventSink,
        DatabaseContext,
        PipelineState,
        QueryInput,
    )

    original = [
        _row("orders"), _row("audit_log"), _row("customers"), _row("events"),
    ]
    finder_tables = []
    analyzer_tables = []

    class Analyzer:
        calls = 0

        async def get_analysis(self, combined_tables, **_kwargs):
            self.calls += 1
            analyzer_tables.append([row[0] for row in combined_tables])
            if self.calls == 1:
                return {
                    "is_sql_translatable": False,
                    "sql_query": "",
                    "table_descriptions": ["shipment records"],
                    "column_descriptions": [],
                    "unlikely_relevant_tables": ["AUDIT_LOG"],
                    "tables_used": [],
                }
            return {
                "is_sql_translatable": True,
                "sql_query": "SELECT id FROM shipments",
                "table_descriptions": [],
                "column_descriptions": [],
            }

    class Finder:
        async def find(self, tables, **_kwargs):
            finder_tables.append([row[0] for row in tables])
            return SimpleNamespace(
                tables=[
                    _row("orders"), _row("customers"), _row("events"),
                    _row("shipments"),
                ],
                safe_metadata=lambda: {
                    "retrieval_version": "schema-retrieval-v2",
                },
            )

    state = PipelineState(
        QueryInput(
            request_id="v2-prune-request", user_id="u", graph_id="sales",
            question="show shipments",
        ),
        namespaced_graph_id="u_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn_ref", dialect="mysql",
        ),
        raw_schema_tables=tuple(original),
    )
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        Analyzer(), Finder(), best_effort_enabled=False, max_rounds=1,
        delivery_sink=sink,
    ).run(create_execution_context("u", "sales", request_id="v2-prune-request"), state)

    assert finder_tables == [["orders", "customers", "events"]]
    assert analyzer_tables == [
        ["orders", "audit_log", "customers", "events"],
        ["orders", "customers", "events", "shipments"],
    ]
    event = next(event for event in sink.events if event.type == "schema_reexploration")
    assert event.payload["pruning_requested_count"] == 1
    assert event.payload["pruning_accepted_count"] == 1
    assert list(event.payload["pruning_accepted_table_names"]) == ["audit_log"]
    assert list(event.payload["retained_original_table_names"]) == [
        "orders", "customers", "events",
    ]
    assert list(event.payload["new_table_names"]) == ["shipments"]
    assert result.value.sql_candidate.sql == "SELECT id FROM shipments"


@pytest.mark.integration
async def test_v2_pruning_no_new_table_restores_original_schema():
    """A failed replan must not permanently discard a softly-pruned table."""

    from api.observability import create_execution_context
    from api.pipeline_v2 import (
        AnalysisAndReplanStage,
        BufferedDeliveryEventSink,
        DatabaseContext,
        PipelineState,
        QueryInput,
    )

    original = [
        _row("orders"), _row("audit_log"), _row("customers"), _row("events"),
    ]
    retained = [original[0], original[2], original[3]]
    finder_tables = []

    class Analyzer:
        async def get_analysis(self, combined_tables, **_kwargs):
            del combined_tables
            return {
                "is_sql_translatable": False,
                "sql_query": "",
                "table_descriptions": ["shipment records"],
                "column_descriptions": [],
                "unlikely_relevant_tables": ["audit_log"],
                "tables_used": [],
            }

    class Finder:
        async def find(self, tables, include_neighbor=False, **_kwargs):
            finder_tables.append((bool(include_neighbor), [
                row[0] for row in tables
            ]))
            return SimpleNamespace(
                tables=retained,
                safe_metadata=lambda: {
                    "retrieval_version": "schema-retrieval-v2",
                },
            )

    state = PipelineState(
        QueryInput(
            request_id="v2-restore-request", user_id="u", graph_id="sales",
            question="show shipments",
        ),
        namespaced_graph_id="u_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn_ref", dialect="mysql",
        ),
        raw_schema_tables=tuple(original),
    )
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        Analyzer(), Finder(), best_effort_enabled=False, max_rounds=1,
        followup_generator=lambda *_args, **_kwargs: "clarify",
        delivery_sink=sink,
    ).run(create_execution_context("u", "sales", request_id="v2-restore-request"), state)

    assert finder_tables == [
        (False, ["orders", "customers", "events"]),
        (True, ["orders", "customers", "events"]),
    ]
    assert [row[0] for row in result.value.raw_schema_tables] == [
        "orders", "audit_log", "customers", "events",
    ]
    events = [event for event in sink.events if event.type == "schema_reexploration"]
    assert [event.payload["termination_reason"] for event in events] == [
        "no_schema_progress", "neighbor_no_schema_progress",
    ]
    assert result.value.sql_candidate is None
