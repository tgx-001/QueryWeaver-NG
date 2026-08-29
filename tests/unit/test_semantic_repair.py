"""P0-D constrained semantic repair contracts and routing."""

import pytest

from api.observability import create_execution_context
from api.pipeline_v2 import (
    BufferedDeliveryEventSink,
    DatabaseContext,
    PipelineState,
    QueryInput,
    SemanticRepairStage,
    SqlCandidate,
    build_default_stages,
)
from api.semantic import (
    SemanticIntent,
    SemanticRepairAgent,
    SemanticRepairRequest,
    SemanticRepairResponse,
    SemanticSource,
    SemanticViolation,
)
from api.config import Config


pytestmark = pytest.mark.unit


def _source() -> dict:
    return {"kind": "question", "confidence": 1.0}


def _intent(**changes):
    value = {
        "operation": "select",
        "projections": [{
            "expression_kind": "column",
            "requested_name": "id",
            "source": _source(),
        }],
        "confidence": 0.95,
    }
    value.update(changes)
    return value


def _state(*, sql="SELECT name FROM orders", intent=None):
    return PipelineState(
        QueryInput(
            request_id="repair-request",
            user_id="user-1",
            graph_id="sales",
            question="Show the order id",
        ),
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn-ref", dialect="mysql",
        ),
        raw_schema_tables=(
            ["orders", "Orders", "[]", [{"columnName": "id"}, {"columnName": "name"}]],
        ),
        analysis_result={"semantic_intent": intent or _intent()},
        sql_candidate=SqlCandidate(sql=sql, dialect="mysql"),
    )


def _context():
    return create_execution_context("user-1", "sales", request_id="repair-request")


class _Repairer:
    def __init__(self, sql):
        self.sql = sql
        self.calls = 0
        self.requests = []

    async def repair(self, request):
        self.calls += 1
        self.requests.append(request)
        return {"sql_query": self.sql}


async def test_repair_accepts_only_post_checker_candidate_and_emits_safe_summary():
    repairer = _Repairer("SELECT id FROM orders")
    sink = BufferedDeliveryEventSink()
    result = await SemanticRepairStage(
        enabled=True,
        mode="observe",
        repairer=repairer,
        delivery_sink=sink,
    ).run(_context(), _state())

    assert result.status == "success"
    assert result.value.sql_candidate.sql == "SELECT id FROM orders"
    assert result.value.sql_candidate.source == "semantic_repair"
    assert result.value.semantic_repair["accepted"] is True
    assert result.value.semantic_repair["repair_attempts"] == 1
    assert repairer.calls == 1
    assert isinstance(repairer.requests[0], SemanticRepairRequest)
    payload = sink.events[0].payload
    assert payload["accepted"] is True
    assert "sql_query" not in payload
    assert "current_sql" not in payload


async def test_unclear_intent_does_not_call_repair_and_preserves_sql():
    repairer = _Repairer("SELECT id FROM orders")
    state = _state(intent=_intent(confidence=0.2, ambiguity_codes=["missing_caliber"]))
    result = await SemanticRepairStage(
        enabled=True, repairer=repairer,
    ).run(_context(), state)

    assert result.status == "success"
    assert result.value.sql_candidate.sql == state.sql_candidate.sql
    assert result.value.semantic_repair["reason"] == "intent_unclear"
    assert repairer.calls == 0


async def test_non_repairable_checker_result_does_not_call_repair():
    repairer = _Repairer("SELECT id FROM orders")
    # No semantic projection means the checker has no rule to repair.
    result = await SemanticRepairStage(
        enabled=True, repairer=repairer,
    ).run(_context(), _state(intent=_intent(projections=[])))

    assert result.status == "success"
    assert result.value.sql_candidate.sql == "SELECT name FROM orders"
    # With no requested projection the intent is intentionally not clear
    # enough to authorize a local semantic edit.
    assert result.value.semantic_repair["reason"] == "intent_unclear"
    assert repairer.calls == 0


async def test_failed_post_check_keeps_original_sql_and_uses_one_attempt():
    repairer = _Repairer("SELECT customer_id FROM orders")
    state = _state()
    result = await SemanticRepairStage(
        enabled=True, mode="enforce", repairer=repairer, max_attempts=1,
    ).run(_context(), state)

    assert result.status == "success"
    assert result.value.sql_candidate.sql == state.sql_candidate.sql
    assert result.value.semantic_repair["status"] == "rejected"
    assert result.value.semantic_repair["reason"] == "post_repair_semantic_check_failed"
    assert result.value.semantic_repair["accepted"] is False
    assert repairer.calls == 1


async def test_repair_agent_uses_native_structured_output(monkeypatch):
    import api.semantic.repair as repair_module

    captured = {}

    async def fake_completion(_messages, *_args, **kwargs):
        captured.update(kwargs)
        return '{"sql_query":"SELECT id FROM orders"}'

    monkeypatch.setattr(repair_module, "run_completion", fake_completion)
    request = SemanticRepairRequest(
        question="Show the order id",
        current_sql="SELECT name FROM orders",
        intent=SemanticIntent.model_validate(_intent()),
        schema_text="orders(id, name)",
        violations=(SemanticViolation(
            rule_id="semantic.projection.coverage",
            severity="error",
            intent_path="projections[0]",
            sql_evidence="name",
            message_for_model="Return id",
            repairable=True,
        ),),
    )
    result = await SemanticRepairAgent().repair(request)

    assert isinstance(result, SemanticRepairResponse)
    assert result.sql_query == "SELECT id FROM orders"
    assert captured["response_format"] is SemanticRepairResponse


async def test_repair_agent_retries_outer_format_failure_with_safe_diagnostics(monkeypatch):
    import api.semantic.repair as repair_module

    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True)
    sleeps = []
    async def fake_sleep(policy, number):
        sleeps.append((policy.total_attempts, number))

    monkeypatch.setattr(repair_module, "sleep_for_retry", fake_sleep)
    responses = iter([
        "not-json-and-never-published",
        '{"sql_query":"SELECT id FROM orders"}',
    ])
    captured = []

    async def fake_completion(messages, *_args, **kwargs):
        captured.append((messages, kwargs))
        return next(responses)

    monkeypatch.setattr(repair_module, "run_completion", fake_completion)
    request = SemanticRepairRequest(
        question="Show the order id",
        current_sql="SELECT name FROM orders",
        intent=SemanticIntent.model_validate(_intent()),
        schema_text="orders(id, name)",
        violations=(SemanticViolation(
            rule_id="semantic.projection.coverage",
            severity="error",
            intent_path="projections[0]",
            sql_evidence="name",
            message_for_model="Return id",
            repairable=True,
        ),),
    )

    agent = SemanticRepairAgent()
    result = await agent.repair(request)

    assert result.sql_query == "SELECT id FROM orders"
    assert len(captured) == 2
    assert all(item[1]["application_retries"] is False for item in captured)
    assert captured[1][1]["response_format"] is SemanticRepairResponse
    assert any("not valid" in str(message).lower() for message in captured[1][0])
    assert sleeps == [(2, 1)]
    diagnostics = agent.last_diagnostics
    assert diagnostics["attempts"] == 2
    assert diagnostics["cause_type"] is None
    assert diagnostics["reason"] == "ok"


async def test_repair_agent_failure_exposes_only_safe_cause_fields(monkeypatch):
    import api.semantic.repair as repair_module
    from api.model_errors import ModelAuthenticationError

    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True)

    async def rejected(*_args, **_kwargs):
        raise ModelAuthenticationError(status_code=401)

    monkeypatch.setattr(repair_module, "run_completion", rejected)
    request = SemanticRepairRequest(
        question="Show the order id",
        current_sql="SELECT name FROM orders",
        intent=SemanticIntent.model_validate(_intent()),
    )
    agent = SemanticRepairAgent()
    with pytest.raises(repair_module.SemanticRepairError) as error_info:
        await agent.repair(request)

    error = error_info.value
    assert error.cause_type == "ModelAuthenticationError"
    assert error.provider_code == "model_authentication_failed"
    assert error.status_code == 401
    assert error.retryable is False
    assert error.attempts == 1
    assert "raw" not in str(error).lower()
    assert agent.last_diagnostics["attempts"] == 1
    assert "response" not in repr(agent.last_diagnostics)


async def test_projection_repair_removes_only_unrequested_trailing_column():
    repairer = _Repairer("SELECT id FROM orders")
    result = await SemanticRepairStage(
        enabled=True, repairer=repairer,
    ).run(
        _context(),
        _state(sql="SELECT id, asciiName FROM orders ORDER BY asciiName"),
    )

    assert result.status == "success"
    assert result.value.sql_candidate.sql == (
        "SELECT id FROM orders ORDER BY asciiName"
    )
    assert result.value.semantic_repair["reason"] == "deterministic_projection_repair"
    assert result.value.semantic_repair["repair_method"] == "deterministic_projection"
    assert repairer.calls == 0


def test_default_stage_order_routes_repair_before_validation_and_governance(monkeypatch):
    monkeypatch.setattr(Config, "SEMANTIC_LAYER_ENABLED", True)
    monkeypatch.setattr(Config, "SEMANTIC_REPAIR_ENABLED", True)
    monkeypatch.setattr(Config, "SEMANTIC_REPAIR_MAX_ATTEMPTS", 1)
    stages = build_default_stages(
        "user-1", "sales", dependencies={"semantic_repairer": _Repairer("SELECT id FROM orders")},
    )
    names = [stage.name for stage in stages]
    assert names.index("semantic_repair") < names.index("semantic_validation")
    assert names.index("semantic_validation") < names.index("sql_governance")
