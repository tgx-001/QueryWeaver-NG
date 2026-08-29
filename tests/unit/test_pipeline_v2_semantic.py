"""Pipeline V2 semantic context and conformance stage contracts."""

import pytest

from api.observability import create_execution_context
from api.pipeline_v2 import (
    BufferedDeliveryEventSink,
    DatabaseContext,
    PipelineState,
    QueryInput,
    SemanticContextStage,
    SemanticValidationStage,
    SqlCandidate,
)
from api.semantic import SemanticContextBuilder

pytestmark = pytest.mark.unit


def context():
    return create_execution_context(
        "user-1", "sales", request_id="semantic-request",
    )


def state(*, intent=None):
    analysis = {"semantic_intent": intent} if intent else {}
    return PipelineState(
        QueryInput(
            request_id="semantic-request",
            user_id="user-1",
            graph_id="sales",
            question="Show the top order id",
            instructions="Use current orders only",
        ),
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", "mysql", "conn_ref", dialect="mysql",
            user_rules="current means status = active",
        ),
        raw_schema_tables=(
            ["orders", "Orders", "[]", [{"columnName": "id"}]],
        ),
        analysis_result=analysis,
        sql_candidate=SqlCandidate(
            sql="SELECT id FROM orders ORDER BY id DESC LIMIT 1",
            dialect="mysql",
        ),
    )


async def test_semantic_context_is_source_labelled_and_bounded():
    sink = BufferedDeliveryEventSink()
    result = await SemanticContextStage(
        SemanticContextBuilder(max_chars=1024),
        enabled=True,
        delivery_sink=sink,
    ).run(context(), state())

    assert result.status == "success"
    assert result.value.semantic_context["used_chars"] <= 1024
    assert result.value.semantic_context["fragments"]
    assert sink.events[0].type == "semantic_context"
    assert "sql" not in sink.events[0].payload


async def test_semantic_validation_observe_does_not_block_and_enforce_can_reject():
    intent = {
        "operation": "select",
        "projections": [{
            "expression_kind": "column",
            "requested_name": "id",
            "source": {"kind": "question", "confidence": 1.0},
        }],
        "ordering": ["id DESC"],
        "limit": 1,
        "confidence": 1.0,
    }
    observed = await SemanticValidationStage(
        enabled=True, mode="observe",
    ).run(context(), state(intent=intent))
    assert observed.status == "success"
    assert observed.value.semantic_validation["status"] in {"pass", "warning"}

    wrong_intent = {
        **intent,
        "projections": [{
            "expression_kind": "column",
            "requested_name": "customer_name",
            "source": {"kind": "question", "confidence": 1.0},
        }],
    }
    rejected = await SemanticValidationStage(
        enabled=True, mode="enforce",
    ).run(context(), state(intent=wrong_intent))
    assert rejected.status == "rejected"
    assert rejected.error.code == "semantic_conformance_failed"


async def test_missing_optional_intent_is_warning_in_observe_mode():
    result = await SemanticValidationStage(
        enabled=True, mode="observe",
    ).run(context(), state())
    assert result.status == "success"
    assert result.value.semantic_validation["intent_fallback"] is True
    assert tuple(result.value.semantic_validation["violation_codes"]) == (
        "semantic.intent.missing",
    )
