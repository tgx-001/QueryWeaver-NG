"""Golden compatibility contracts for the opt-in Pipeline V2 facade.

The production legacy path requires a graph store, a model endpoint and a
database loader.  Those dependencies are intentionally absent from unit and
CI environments, so this file uses a small, explicit legacy golden fixture
for the same semantic inputs and executes the real eight V2 stages with
injected in-process capabilities.  The fixture is a compatibility oracle, not
an assertion that a live legacy service was contacted.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable, Mapping

import pytest

from api.capabilities import DialectRegistry
from api.core.pipeline import build_destructive_confirmation_message
from api.core.result_models import QueryResult
from api.loaders.base_loader import QueryRows
from api.observability import create_execution_context
from api.pipeline_v2 import (
    DatabaseContext,
    PipelineEvent,
    PipelineOrchestrator,
    PipelineState,
    PipelineV2Facade,
    QueryInput,
    SqlCandidate,
)


pytestmark = pytest.mark.integration


def _chat(question: str, *, use_memory: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        chat=[question],
        result=[],
        instructions=None,
        custom_api_key="golden-api-key",
        custom_model="test-model",
        use_user_rules=True,
        use_memory=use_memory,
    )


@dataclass(frozen=True)
class _GoldenCase:
    name: str
    question: str
    sql: str
    analyzer_answer: Mapping[str, Any]
    legacy_events: tuple[dict[str, Any], ...]
    legacy_result: Mapping[str, Any]
    outcome: str
    evaluator: Callable[..., Mapping[str, Any]] | None = None
    runner_mode: str = "success"
    graph_id: str = "sales"
    extra_table_on_replan: bool = False


def _event(event_type: str, *, final: bool = False, **payload: Any) -> dict[str, Any]:
    """Create the stable subset shared by legacy and V2 event contracts."""

    result = {"type": event_type, "final_response": final}
    result.update(payload)
    return result


def _prefix() -> list[dict[str, Any]]:
    return [
        _event("reasoning_step", message="Step 1: Analyzing user query and generating SQL..."),
        _event("reasoning_step", message="Step 1a: Database context loaded"),
        _event("reasoning_step", message="Step 1b: Query intent validated"),
        _event("reasoning_step", message="Step 1c: Retrieved 1 relevant schema table(s)"),
        _event("reasoning_step", message="Step 1d: Generating SQL from the selected schema"),
    ]


def _result_contract(result: QueryResult) -> dict[str, Any]:
    """Compare only the flat public fields; timings and request IDs are new."""

    def _text(value: Any) -> Any:
        # Empty list fields from an Agent payload historically surface as an
        # empty marker in one implementation and an empty string in another.
        return "" if value in ("- ", [], ()) else value

    return {
        "sql_query": result.sql_query,
        "results": result.results,
        "ai_response": result.ai_response,
        "error_message": result.error_message,
        "confidence": result.confidence,
        "is_valid": result.is_valid,
        "is_destructive": result.is_destructive,
        "requires_confirmation": result.requires_confirmation,
        "replanning_rounds": result.replanning_rounds,
        "supplementary_tables": result.supplementary_tables,
        "result_truncated": result.result_truncated,
        "result_row_limit": result.result_row_limit,
        "missing_information": _text(result.missing_information),
        "ambiguities": _text(result.ambiguities),
        "explanation": _text(result.explanation),
    }


def _canonical_events(items: list[Any]) -> list[dict[str, Any]]:
    """Drop only V2 envelope fields, retaining compatibility payload fields."""

    fields = (
        "final_response", "message", "error_code", "data", "sql_query",
        "operation_type", "round", "num_new_tables", "new_tables", "row_limit",
        "conf", "miss", "amb", "exp", "is_valid", "replanning_rounds",
        "supplementary_tables", "attempts", "healed_sql",
    )
    result = []
    for item in items:
        if not isinstance(item, Mapping) or "type" not in item:
            continue
        canonical = {"type": item["type"]}
        for key in fields:
            if key in item:
                value = item[key]
                canonical[key] = "" if key in {"miss", "amb"} and value in ([], ()) else value
        # A demo rejection in the old path predates stable error_code.  The
        # normalization records the new stable code without hiding a change in
        # the event type/message contract.
        if canonical["type"] == "error" and canonical.get("message") == (
            "Destructive operation not allowed on demo graphs"
        ):
            canonical.setdefault("error_code", "demo_write_blocked")
        result.append(canonical)
    return result


def _legacy_fixture(case: _GoldenCase) -> tuple[list[dict[str, Any]], Mapping[str, Any]]:
    """Return the fixed legacy oracle for one semantic case."""

    return list(case.legacy_events), dict(case.legacy_result)


def _allowed_evaluator(*_args: Any, **_kwargs: Any) -> Mapping[str, Any]:
    return {
        "enabled": False,
        "mode": "observe",
        "phase": "generated",
        "status": "disabled",
        "allowed": True,
        "inspection": {},
        "violations": [],
    }


def _blocked_evaluator(*_args: Any, **_kwargs: Any) -> Mapping[str, Any]:
    return {
        "enabled": True,
        "mode": "enforce",
        "phase": "generated",
        "status": "rejected",
        "allowed": False,
        "stable_error_code": "sql_complexity_limit",
        "inspection": {"signature": "sig-blocked", "core_signature": "core-blocked"},
        "violations": [{"code": "join_limit", "severity": "error"}],
    }


def _cases() -> tuple[_GoldenCase, ...]:
    rows = [{"id": 1}]
    normal_prefix = _prefix()
    normal_events = normal_prefix + [
        _event(
            "sql_query", data="SELECT id FROM orders", conf=0.9, miss=[], amb=[],
            exp="read orders", is_valid=True, replanning_rounds=0,
            supplementary_tables=[],
        ),
        _event("reasoning_step", message="Step 2: Executing SQL query"),
        _event("query_result", data=rows),
        _event(
            "result_truncated", message=(
                "Query returned more rows than the configured limit; showing the first 1 rows."
            ), row_limit=1,
        ),
        _event("reasoning_step", message="Step 3: Generating user-friendly response"),
        _event("ai_response", final=True, message="There is one order."),
    ]
    normal_result = {
        "sql_query": "SELECT id FROM orders", "results": rows,
        "ai_response": "There is one order.", "error_message": None,
        "confidence": 0.9, "is_valid": True, "is_destructive": False,
        "requires_confirmation": False, "replanning_rounds": 0,
        "supplementary_tables": [], "result_truncated": True,
        "result_row_limit": 1, "missing_information": "", "ambiguities": "",
        "explanation": "read orders",
    }

    off_topic_message = "Off topic question: not database-related"
    off_topic_events = _prefix()[:2] + [
        _event("followup_questions", final=True, message=off_topic_message),
    ]
    off_topic_result = {
        "sql_query": "", "results": [], "ai_response": off_topic_message,
        "error_message": None, "confidence": 0.0, "is_valid": False,
        "is_destructive": False, "requires_confirmation": False,
        "replanning_rounds": 0, "supplementary_tables": [],
        "result_truncated": False, "result_row_limit": None,
        "missing_information": "", "ambiguities": "", "explanation": "",
    }

    followup = "Please specify the customer."
    replan_events = _prefix() + [
        _event(
            "schema_reexploration", round=1, num_new_tables=1,
            new_tables=["customers"],
            message="Step 1b: Re-exploring schema (round 1/3) - found 1 additional table(s)",
        ),
        _event(
            "sql_query", data="", conf=0.2, miss="customer", amb="",
            exp="", is_valid=False, replanning_rounds=1,
            supplementary_tables=["customers"],
        ),
        _event("followup_questions", final=True, message=followup,
               missing_information="customer"),
    ]
    replan_result = {
        "sql_query": "", "results": [], "ai_response": followup,
        "error_message": None, "confidence": 0.2, "is_valid": False,
        "is_destructive": False, "requires_confirmation": False,
        "replanning_rounds": 1, "supplementary_tables": ["customers"],
        "result_truncated": False, "result_row_limit": None,
        "missing_information": "customer", "ambiguities": "",
        "explanation": "",
    }

    governance_events = _prefix() + [
        _event("sql_query", data="SELECT id FROM orders", conf=0.9,
               miss=[], amb=[], exp="read orders", is_valid=True,
               replanning_rounds=0, supplementary_tables=[]),
        _event("sql_governance", error_code="sql_complexity_limit"),
        _event("error", final=True, error_code="sql_complexity_limit",
               message="SQL governance policy rejected the query"),
    ]
    governance_result = {
        "sql_query": "SELECT id FROM orders", "results": [],
        "ai_response": "SQL governance policy rejected the query",
        "error_message": "SQL governance policy rejected the query",
        "confidence": 0.9, "is_valid": False, "is_destructive": False,
        "requires_confirmation": False, "replanning_rounds": 0,
        "supplementary_tables": [], "result_truncated": False,
        "result_row_limit": None, "missing_information": "",
        "ambiguities": "", "explanation": "read orders",
    }

    demo_sql = "DELETE FROM orders"
    demo_message = "Destructive operation not allowed on demo graphs"
    demo_events = _prefix() + [
        _event("sql_query", data=demo_sql, conf=0.9, miss=[], amb=[],
               exp="remove orders", is_valid=True, replanning_rounds=0,
               supplementary_tables=[]),
        _event("error", final=True, error_code="demo_write_blocked", message=demo_message),
    ]
    demo_result = {
        "sql_query": demo_sql, "results": [], "ai_response": demo_message,
        "error_message": demo_message, "confidence": 0.9, "is_valid": True,
        "is_destructive": True, "requires_confirmation": False,
        "replanning_rounds": 0, "supplementary_tables": [],
        "result_truncated": False, "result_row_limit": None,
        "missing_information": "", "ambiguities": "", "explanation": "remove orders",
    }

    confirmation_sql = "DELETE FROM orders"
    confirmation_message = build_destructive_confirmation_message("DELETE", confirmation_sql)
    confirmation_events = _prefix() + [
        _event("sql_query", data=confirmation_sql, conf=0.9, miss=[], amb=[],
               exp="remove orders", is_valid=True, replanning_rounds=0,
               supplementary_tables=[]),
        _event("destructive_confirmation", sql_query=confirmation_sql,
               operation_type="DELETE", message=confirmation_message),
    ]
    confirmation_result = {
        "sql_query": confirmation_sql, "results": [],
        "ai_response": confirmation_message, "error_message": None,
        "confidence": 0.9, "is_valid": True, "is_destructive": True,
        "requires_confirmation": True, "replanning_rounds": 0,
        "supplementary_tables": [], "result_truncated": False,
        "result_row_limit": None, "missing_information": "",
        "ambiguities": "", "explanation": "remove orders",
    }

    bad_sql = "SELECT missing FROM orders"
    healed_sql = "SELECT id FROM orders"
    healing_events = _prefix() + [
        _event("sql_query", data=bad_sql, conf=0.9, miss=[], amb=[],
               exp="read orders", is_valid=True, replanning_rounds=0,
               supplementary_tables=[]),
        _event("reasoning_step", message="Step 2: Executing SQL query"),
        _event("reasoning_step", message="Step 2a: SQL execution failed, attempting to heal query..."),
        _event("healing_success", healed_sql=healed_sql, attempts=1,
               message="✅ Query healed and executed successfully after 1 attempt(s)"),
        _event("query_result", data=rows),
        _event("reasoning_step", message="Step 3: Generating user-friendly response"),
        _event("ai_response", final=True, message="There is one order."),
    ]
    healing_result = dict(normal_result)
    healing_result["sql_query"] = healed_sql
    healing_result["result_truncated"] = False
    healing_result["result_row_limit"] = None

    return (
        _GoldenCase(
            "select_truncated", "show orders", "SELECT id FROM orders",
            {"is_sql_translatable": True, "sql_query": "SELECT id FROM orders",
             "confidence": 0.9, "explanation": "read orders",
             "missing_information": [], "ambiguities": []},
            tuple(normal_events), normal_result, "select",
        ),
        _GoldenCase(
            "off_topic", "what is the weather", "",
            {"is_sql_translatable": True, "sql_query": "SELECT id FROM orders",
             "confidence": 0.9, "explanation": "", "missing_information": [],
             "ambiguities": []}, tuple(off_topic_events), off_topic_result, "off_topic",
        ),
        _GoldenCase(
            "analysis_replan_followup", "show the customer order", "",
            {"is_sql_translatable": False, "sql_query": "", "confidence": 0.2,
             "explanation": "", "missing_information": "customer",
             "ambiguities": "", "table_descriptions": ["customers"]},
            tuple(replan_events), replan_result, "followup", extra_table_on_replan=True,
        ),
        _GoldenCase(
            "governance_enforce_reject", "show orders", "SELECT id FROM orders",
            {"is_sql_translatable": True, "sql_query": "SELECT id FROM orders",
             "confidence": 0.9, "explanation": "read orders",
             "missing_information": [], "ambiguities": []},
            tuple(governance_events), governance_result, "governance", evaluator=_blocked_evaluator,
        ),
        _GoldenCase(
            "demo_destructive_block", "delete orders", demo_sql,
            {"is_sql_translatable": True, "sql_query": demo_sql, "confidence": 0.9,
             "explanation": "remove orders", "missing_information": [], "ambiguities": []},
            tuple(demo_events), demo_result, "demo", graph_id="demo_sales",
        ),
        _GoldenCase(
            "destructive_confirmation", "delete orders", confirmation_sql,
            {"is_sql_translatable": True, "sql_query": confirmation_sql, "confidence": 0.9,
             "explanation": "remove orders", "missing_information": [], "ambiguities": []},
            tuple(confirmation_events), confirmation_result, "confirmation",
        ),
        _GoldenCase(
            "healing_success", "show orders with a broken column", bad_sql,
            {"is_sql_translatable": True, "sql_query": bad_sql, "confidence": 0.9,
             "explanation": "read orders", "missing_information": [], "ambiguities": []},
            tuple(healing_events), healing_result, "healing", runner_mode="heal",
        ),
    )


class _Runner:
    def __init__(self, mode: str):
        self.mode = mode
        self.calls: list[str] = []
        self.failed = False

    async def execute(self, sql: str, *, timeout_seconds=None, max_rows=None) -> QueryRows:
        del timeout_seconds, max_rows
        self.calls.append(sql)
        if self.mode == "heal" and not self.failed:
            self.failed = True
            raise RuntimeError("driver failed at postgresql://db:secret@example/sales")
        truncated = self.mode == "success_truncated"
        return QueryRows([{"id": 1}], truncated=truncated, row_limit=1 if truncated else None)


class _CapabilityFactory:
    def __init__(self, mode: str):
        self.runner = _Runner(mode)
        self.released: list[Any] = []
        self.bundle = SimpleNamespace(
            database_type="postgresql",
            connection_ref="opaque-golden-ref",
            dialect=DialectRegistry().get("postgresql"),
            runner=self.runner,
        )

    def create(self, _url: str, read_only: bool = True):
        assert read_only is True
        return self.bundle

    def release(self, bundle: Any) -> None:
        self.released.append(bundle)


class _Analyzer:
    def __init__(self, answer: Mapping[str, Any], *, replan: bool = False):
        self.answer = dict(answer)
        self.replan = replan
        self.calls = 0

    async def get_analysis(self, *args: Any, **kwargs: Any) -> Mapping[str, Any]:
        del args, kwargs
        self.calls += 1
        answer = dict(self.answer)
        if self.replan and self.calls > 1:
            # Keep the follow-up terminal outcome after one successful schema
            # expansion, matching the legacy fixture's bounded loop.
            answer["table_descriptions"] = ["customers"]
        return answer


class _Healer:
    async def heal_and_execute(self, *, execute_sql_func, **kwargs: Any) -> Mapping[str, Any]:
        del kwargs
        healed_sql = "SELECT id FROM orders"
        rows = await execute_sql_func(healed_sql)
        return {"success": True, "sql_query": healed_sql, "query_results": rows, "attempts": 1}


def _dependencies(case: _GoldenCase) -> tuple[dict[str, Any], _CapabilityFactory]:
    factory = _CapabilityFactory("heal" if case.runner_mode == "heal" else "success_truncated")
    analyzer = _Analyzer(case.analyzer_answer, replan=case.extra_table_on_replan)

    def schema_finder(_graph_id, _history, _description=None, descriptions=None):
        if descriptions:
            return [["customers", "Customers", "[]", [{"name": "id", "dataType": "integer"}]]]
        return [["orders", "Orders", "[]", [{"name": "id", "dataType": "integer"}]]]

    async def evaluator(sql, database_type, phase="generated", **_kwargs):
        del sql, database_type, phase
        if case.evaluator is not None:
            return case.evaluator()
        return _allowed_evaluator()

    async def relevancy(question, _description):
        if case.outcome == "off_topic":
            return {"status": "Off-topic", "reason": "not database-related", "suggestions": []}
        return {"status": "On-topic", "reason": "database", "suggestions": []}

    dependencies = {
        "graph_resolver": lambda *_args: case.graph_id,
        "db_description_loader": lambda *_args: ("Orders database", "postgresql://db:secret@example/sales"),
        "user_rules_loader": lambda *_args: "",
        "capability_factory": factory,
        "dialect_registry": DialectRegistry(),
        "relevancy_checker": relevancy,
        "schema_finder": schema_finder,
        "metric_finder": lambda *_args: [],
        "metrics_enabled": False,
        "memory_factory": lambda *_args: None,
        "analyzer_factory": lambda *_args: analyzer,
        "governance_evaluator": evaluator,
        "followup_generator": lambda *_args: "Please specify the customer.",
        "formatter": lambda *_args: "There is one order.",
        "persistence": None,
    }
    if case.runner_mode == "heal":
        dependencies["healer"] = _Healer()
    return dependencies, factory


async def _run_case(
    case: _GoldenCase, monkeypatch,
) -> tuple[list[Any], QueryResult, Any, _CapabilityFactory, Any]:
    # The real default demo detector reads this existing prefix, so the test
    # marks only the fixture graph as a demo without changing production code.
    if case.outcome == "demo":
        import api.core.pipeline as pipeline
        monkeypatch.setattr(pipeline, "GENERAL_PREFIX", "demo_")
    dependencies, factory = _dependencies(case)
    context = create_execution_context("golden-user", case.graph_id, request_id=f"golden-{case.name}")
    captured: dict[str, Any] = {}

    class CapturingOrchestrator(PipelineOrchestrator):
        async def run(self, run_context, value):
            result = await super().run(run_context, value)
            captured["result"] = result
            return result

    def orchestrator_factory(stages):
        return CapturingOrchestrator(stages)

    items = [
        item async for item in PipelineV2Facade(
            dependencies=dependencies,
            orchestrator_factory=orchestrator_factory,
        ).stream("golden-user", case.graph_id, _chat(case.question), execution_context=context)
    ]
    return items[:-1], items[-1].value, context, factory, captured.get("result")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _cases(), ids=lambda item: item.name)
async def test_real_v2_eight_stages_match_legacy_golden_contract(case, monkeypatch):
    legacy_events, legacy_result = _legacy_fixture(case)
    v2_events, v2_result, _context, factory, _internal = await _run_case(case, monkeypatch)

    assert _canonical_events(v2_events) == _canonical_events(legacy_events), (
        case.name, _canonical_events(v2_events), factory.runner.calls,
    )
    assert _result_contract(v2_result) == dict(legacy_result)
    assert factory.released == [factory.bundle]


@pytest.mark.asyncio
async def test_internal_pipeline_trace_event_and_state_serialization_is_secret_free(monkeypatch):
    case = _cases()[0]
    v2_events, _result, context, _factory, internal_result = await _run_case(case, monkeypatch)
    internal = str(context.trace.to_dict()) + str(internal_result.events)
    assert "SELECT id FROM orders" not in internal
    assert "postgresql://" not in internal
    assert "golden-api-key" not in internal

    query_input = QueryInput(
        request_id="privacy-1", user_id="user", graph_id="sales", question="show orders",
    )
    state = PipelineState(
        query_input,
        database_context=DatabaseContext(
            database_id="sales", database_type="postgresql", connection_ref="opaque-ref",
        ),
        sql_candidate=SqlCandidate(
            sql="SELECT id FROM orders", dialect="postgresql", confidence=0.9,
        ),
    )
    state_text = str(state.to_dict()) + repr(state)
    assert "SELECT id FROM orders" not in state_text
    assert "postgresql://" not in state_text
    assert "golden-api-key" not in state_text


def test_pipeline_event_payload_redaction_is_not_an_authorized_delivery_channel():
    event = PipelineEvent.create(
        "sql_query", "analysis", "privacy-event",
        {
            "data": "SELECT id FROM orders",
            "db_url": "postgresql://db:secret@example/sales",
            "api_key": "golden-api-key",
        },
    )
    text = str(event.to_dict()) + repr(event)
    assert "SELECT id FROM orders" not in text
    assert "postgresql://" not in text
    assert "golden-api-key" not in text
