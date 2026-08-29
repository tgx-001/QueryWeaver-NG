"""Pipeline V2 Analysis best-effort recovery tests."""

from api.agents.best_effort_sql import BestEffortSqlError, BestEffortSqlResult
from api.observability import create_execution_context
from api.pipeline_v2 import (
    AnalysisAndReplanStage,
    BufferedDeliveryEventSink,
    DatabaseContext,
    PipelineState,
    QueryInput,
)
from api.pipeline_v2.stages.analysis import (
    _normalize_unlikely_relevant_tables,
)


def test_unlikely_relevant_tables_are_bounded_and_schema_validated():
    tables = [
        ["Orders", "", "Foreign keys: []", []],
        ["Customers", "", "Foreign keys: []", []],
        ["AuditLog", "", "Foreign keys: []", []],
        ["Events", "", "Foreign keys: []", []],
        ["Metrics", "", "Foreign keys: []", []],
    ]
    requested, accepted, retained = _normalize_unlikely_relevant_tables(
        {
            "unlikely_relevant_tables": [
                "auditlog", "AUDITLOG", "missing", "events", "metrics",
            ],
            "tables_used": ["events"],
        },
        tables,
    )

    assert requested == ["auditlog", "missing", "events"]
    assert accepted == ["AuditLog"]
    assert retained == ["Orders", "Customers", "Events", "Metrics"]


def test_unlikely_relevant_tables_keeps_small_schema_intact():
    tables = [
        ["orders", "", "Foreign keys: []", []],
        ["customers", "", "Foreign keys: []", []],
    ]

    requested, accepted, retained = _normalize_unlikely_relevant_tables(
        {"unlikely_relevant_tables": ["orders", "customers"]}, tables,
    )

    assert requested == ["orders", "customers"]
    assert accepted == []
    assert retained == ["orders", "customers"]


def _state(question="show orders", *, with_schema=True):
    query = QueryInput(
        request_id="fallback-request",
        user_id="user-1",
        graph_id="sales",
        question=question,
    )
    tables = (
        (["orders", "Orders", "Foreign keys: []", [
            {"columnName": "id", "keyType": "PRIMARY KEY"},
        ]],)
        if with_schema else
        (["orders", "Orders", "Foreign keys: []", []],)
    )
    return PipelineState(
        query,
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn_ref", dialect="mysql",
            db_description="orders database",
        ),
        raw_schema_tables=tables,
    )


class _RaisingAnalyzer:
    async def get_analysis(self, *_args, **_kwargs):
        raise ValueError("synthetic response parse failure")


class _UntranslatableAnalyzer:
    async def get_analysis(self, *_args, **_kwargs):
        return {
            "is_sql_translatable": False,
            "sql_query": "",
            "confidence": 0.2,
            "missing_information": [],
            "ambiguities": [],
            "explanation": "schema missing",
            "table_descriptions": [],
            "column_descriptions": [],
        }


class _NeedsSchemaAnalyzer:
    async def get_analysis(self, *_args, **_kwargs):
        return {
            "is_sql_translatable": False,
            "sql_query": "",
            "confidence": 0.2,
            "missing_information": [],
            "ambiguities": [],
            "explanation": "schema missing",
            "table_descriptions": ["shipments"],
            "column_descriptions": [],
        }


class _ModelFallback:
    async def generate(self, request):
        assert request.known_tables == ("orders",)
        return BestEffortSqlResult("SELECT id FROM orders", "model", 1)


class _FailingFallback:
    last_diagnostics = {"attempts": 2}

    async def generate(self, _request):
        raise BestEffortSqlError(
            cause_type="format_error", provider_code="invalid_json", attempts=2,
        )


async def test_analysis_exception_uses_model_fallback_and_emits_safe_event():
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        _RaisingAnalyzer(),
        best_effort_generator=_ModelFallback(),
        best_effort_enabled=True,
        max_rounds=0,
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="fallback-request"), _state())

    assert result.status == "success"
    assert result.value.business_terminal == "none"
    assert result.value.sql_candidate.source == "best_effort"
    assert result.value.sql_candidate.sql == "SELECT id FROM orders"
    assert [event.type for event in sink.events] == ["analysis_fallback", "sql_query"]
    fallback_event = sink.events[0]
    assert fallback_event.payload["reason"] == "analysis_error"
    assert fallback_event.payload["method"] == "model"
    assert "sql_query" not in fallback_event.payload
    assert "SELECT" not in repr(fallback_event.payload)


async def test_replan_exhaustion_keeps_deterministic_probe_diagnostic_only():
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        _UntranslatableAnalyzer(),
        best_effort_generator=_FailingFallback(),
        best_effort_enabled=True,
        max_rounds=0,
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="fallback-request"), _state())

    assert result.status == "success"
    assert result.value.sql_candidate is None
    assert result.value.business_terminal == "followup"
    fallback_event = sink.events[0]
    assert fallback_event.type == "analysis_fallback"
    assert fallback_event.payload["reason"] == "replan_exhausted"
    assert fallback_event.payload["method"] == "model"
    assert fallback_event.payload["deterministic_probe"] is False
    assert fallback_event.payload["diagnostic_probe_available"] is True
    assert fallback_event.payload["best_effort_status"] == "failed"
    assert "SELECT" not in repr(fallback_event.payload)


async def test_best_effort_is_fail_closed_for_write_requests_and_empty_schema():
    for question, with_schema in (("delete orders", True), ("show orders", False)):
        sink = BufferedDeliveryEventSink()
        result = await AnalysisAndReplanStage(
            _UntranslatableAnalyzer(),
            best_effort_generator=_ModelFallback(),
            best_effort_enabled=True,
            max_rounds=0,
            followup_generator=lambda *_args, **_kwargs: "clarify",
            delivery_sink=sink,
        ).run(
            create_execution_context("user-1", "sales", request_id="fallback-request"),
            _state(question, with_schema=with_schema),
        )
        assert result.status == "success"
        assert result.value.business_terminal == "followup"
        assert result.value.sql_candidate is None
        assert [event.type for event in sink.events] == [
            "sql_query", "followup_questions",
        ]


async def test_replan_trace_distinguishes_no_rewrite_descriptions():
    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        _UntranslatableAnalyzer(),
        best_effort_enabled=False,
        max_rounds=2,
        followup_generator=lambda *_args, **_kwargs: "clarify",
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="trace-request"), _state())

    assert result.status == "success"
    assert result.value.business_terminal == "followup"
    sql_event = next(event for event in sink.events if event.type == "sql_query")
    assert sql_event.payload["termination_reason"] == "no_rewrite_descriptions"
    assert sql_event.payload["source"] == "analysis"
    assert result.metadata["replanning_reason"] == "no_rewrite_descriptions"


class _ExplorationResult:
    def __init__(self, tables, metadata=None):
        self.tables = tables
        self._metadata = metadata or {}

    def safe_metadata(self):
        return {
            "retrieval_version": "schema-retrieval-v2",
            "candidate_counts": {"replan_table": 1},
            "schema_fingerprint": "same-schema",
            **self._metadata,
        }


async def test_replan_trace_records_retrieval_error_and_bounded_table_names():
    class FailingFinder:
        async def find(self, *_args, **_kwargs):
            raise RuntimeError("provider password=must-not-leak")

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        _NeedsSchemaAnalyzer(),
        FailingFinder(),
        best_effort_enabled=False,
        max_rounds=1,
        followup_generator=lambda *_args, **_kwargs: "clarify",
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="trace-request"), _state())

    event = next(event for event in sink.events if event.type == "schema_reexploration")
    assert event.payload["source"] == "rewrite_retrieval"
    assert event.payload["termination_reason"] == "supplementary_retrieval_error"
    assert event.payload["returned_table_count"] == 0
    assert event.payload["total_table_count"] == 1
    assert event.payload["final_schema_table_names"] == ("orders",)
    assert "password" not in repr(event.payload).lower()
    assert "must-not-leak" not in repr(event.payload)
    assert result.metadata["replanning_reason"] == "supplementary_retrieval_error"


async def test_replan_trace_separates_neighbor_no_progress_from_rewrite_no_progress():
    existing = _state().raw_schema_tables[0]
    calls = []

    class Finder:
        async def find(
            self, graph_id, queries_history, db_description=None,
            descriptions=None, tables=None, include_neighbor=False, **_kwargs,
        ):
            del graph_id, queries_history, db_description, descriptions, tables
            calls.append(bool(include_neighbor))
            return _ExplorationResult([existing])

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        _NeedsSchemaAnalyzer(),
        Finder(),
        best_effort_enabled=False,
        max_rounds=1,
        followup_generator=lambda *_args, **_kwargs: "clarify",
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="trace-request"), _state())

    events = [event for event in sink.events if event.type == "schema_reexploration"]
    assert calls == [False, True]
    assert events[0].payload["source"] == "rewrite_retrieval"
    assert events[0].payload["termination_reason"] == "no_schema_progress"
    assert events[1].payload["source"] == "neighbor"
    assert events[1].payload["termination_reason"] == "neighbor_no_schema_progress"
    assert result.metadata["replanning_reason"] == "neighbor_no_schema_progress"


async def test_replan_trace_marks_fingerprint_seen_before_delivery():
    original = ["orders", "Orders", "Foreign keys: []", [
        {"columnName": "id", "keyType": "PRIMARY KEY"},
    ]]
    added = ["shipments", "Shipments", "Foreign keys: []", [
        {"columnName": "id", "keyType": "PRIMARY KEY"},
    ]]

    class Finder:
        async def find(self, *_args, **_kwargs):
            return _ExplorationResult([original, added])

    async def second_analysis(*_args, **_kwargs):
        return {
            "is_sql_translatable": False,
            "sql_query": "",
            "table_descriptions": ["shipments"],
            "column_descriptions": [],
            "missing_information": [],
            "ambiguities": [],
        }

    class Analyzer:
        calls = 0

        async def get_analysis(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return {
                    "is_sql_translatable": False,
                    "sql_query": "",
                    "table_descriptions": ["shipments"],
                    "column_descriptions": [],
                    "missing_information": [],
                    "ambiguities": [],
                }
            return await second_analysis()

    def no_progress_budget(_merged, **_kwargs):
        return [original], False

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        Analyzer(),
        Finder(),
        apply_schema_budget_fn=no_progress_budget,
        best_effort_enabled=False,
        max_rounds=1,
        followup_generator=lambda *_args, **_kwargs: "clarify",
        delivery_sink=sink,
    ).run(create_execution_context("user-1", "sales", request_id="trace-request"), _state())

    event = next(event for event in sink.events if event.type == "schema_reexploration")
    assert event.payload["termination_reason"] == "no_schema_progress"
    assert event.payload["schema_fingerprint_seen"] is True
    assert event.payload["schema_fingerprint_changed"] is False
    assert event.payload["new_table_names"] == ("shipments",)
    assert event.payload["final_schema_table_names"] == ("orders",)
    assert result.metadata["replanning_reason"] == "no_schema_progress"


async def test_replan_reanalyzes_when_only_an_existing_table_gets_new_columns(monkeypatch):
    """Column-only retrieval progress must not be mistaken for no new tables."""

    initial = _state()
    calls = []
    monkeypatch.setattr("api.pipeline_v2.stages.analysis.Config.SCHEMA_MAX_COLUMNS_TOTAL", 1)

    class Analyzer:
        async def get_analysis(self, combined_tables, **_kwargs):
            calls.append(combined_tables)
            if len(calls) == 1:
                return {
                    "is_sql_translatable": False,
                    "untranslatable_reason": "schema_gap",
                    "sql_query": "",
                    "table_descriptions": [],
                    "column_descriptions": ["Column containing the shipment date"],
                    "missing_information": [],
                    "ambiguities": [],
                    "explanation": "the date column is not in the current schema",
                }
            assert any(
                column.get("columnName") == "shipped_at"
                for column in combined_tables[0][3]
            )
            return {
                "is_sql_translatable": True,
                "untranslatable_reason": None,
                "sql_query": "SELECT shipped_at FROM orders",
                "table_descriptions": [],
                "column_descriptions": [],
                "missing_information": [],
                "ambiguities": [],
                "explanation": "the retrieved column is sufficient",
            }

    class Finder:
        async def find(self, *_args, **_kwargs):
            return _ExplorationResult([[
                "ORDERS", "", "Foreign keys: []", [
                    {"columnName": "id", "keyType": "PRIMARY KEY"},
                    {"columnName": "shipped_at", "dataType": "datetime"},
                ],
            ]], metadata={
                "matched_column_refs": ["orders.shipped_at"],
                "protected_column_refs": ["orders.shipped_at"],
                "protected_columns_by_table": {"orders": ["shipped_at"]},
            })

    sink = BufferedDeliveryEventSink()
    result = await AnalysisAndReplanStage(
        Analyzer(), Finder(), best_effort_enabled=False, max_rounds=1,
        delivery_sink=sink,
    ).run(
        create_execution_context("user-1", "sales", request_id="column-progress"),
        initial,
    )

    assert result.status == "success"
    assert result.value.sql_candidate is not None
    assert result.value.replanning_rounds == 1
    assert len(calls) == 2
    event = next(event for event in sink.events if event.type == "schema_reexploration")
    assert event.payload["schema_progress_type"] == "new_columns_only"
    assert event.payload["new_column_refs"] == ("orders.shipped_at",)
    assert event.payload["protected_column_refs"] == ("orders.shipped_at",)
    assert "orders.orders.shipped_at" not in repr(event.payload)
    assert event.payload["new_table_count"] == 0


async def test_business_ambiguity_with_authoritative_instructions_uses_one_semantic_retry():
    """Business ambiguity with evidence gets rechecked without schema retrieval."""

    from dataclasses import replace

    state = _state()
    state = state.evolve(query_input=replace(
        state.query_input,
        instructions="Use the default BIRD metric caliber.",
    ))
    calls = []

    class Analyzer:
        async def get_analysis(self, combined_tables, retry_feedback=None, **kwargs):
            del combined_tables
            calls.append({**kwargs, "retry_feedback": retry_feedback})
            if len(calls) == 1:
                return {
                    "is_sql_translatable": False,
                    "untranslatable_reason": "business_ambiguity",
                    "sql_query": "",
                    "table_descriptions": [],
                    "column_descriptions": [],
                    "missing_information": ["metric caliber"],
                    "ambiguities": ["two metric definitions"],
                    "explanation": "ambiguous metric",
                }
            return {
                "is_sql_translatable": True,
                "untranslatable_reason": None,
                "sql_query": "SELECT id FROM orders",
                "table_descriptions": [],
                "column_descriptions": [],
                "missing_information": [],
                "ambiguities": [],
                "explanation": "the instruction resolves the metric",
            }

    class Finder:
        async def find(self, **_kwargs):
            raise AssertionError("business ambiguity must not trigger retrieval")

    result = await AnalysisAndReplanStage(
        Analyzer(), Finder(), best_effort_enabled=False, max_rounds=2,
    ).run(
        create_execution_context("user-1", "sales", request_id="semantic-retry"),
        state,
    )

    assert result.status == "success"
    assert result.value.sql_candidate is not None
    assert len(calls) == 2
    assert result.metadata["semantic_retry_used"] is True
    assert "retry_feedback" in calls[1]
