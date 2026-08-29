"""契约层模型测试（docs/22）。"""

import pytest
from pydantic import ValidationError

from api.agents.analysis_agent import AnalysisResponse
from api.semantic.models import (
    AnalysisSelfCheck,
    SemanticContext,
    SemanticIntent,
    SemanticProjection,
    SemanticSource,
)

pytestmark = pytest.mark.unit


def _source(kind="question"):
    return SemanticSource(kind=kind, source_id="test", confidence=1.0)


def _projection(name="customer_id"):
    return SemanticProjection(
        expression_kind="column",
        requested_name=name,
        resolved_expression=name,
        source=_source(),
    )


def test_semantic_contracts_are_immutable_and_bounded():
    intent = SemanticIntent(projections=(_projection(),), confidence=0.9)
    assert isinstance(intent.projections, tuple)
    with pytest.raises(ValidationError):
        intent.projections += (_projection("name"),)
    with pytest.raises(ValidationError):
        SemanticProjection(
            expression_kind="column",
            requested_name="x" * 129,
            source=_source(),
        )


def test_context_requires_rendered_size_contract():
    context = SemanticContext(rendered="abc", used_chars=3, char_budget=10)
    assert context.to_prompt() == "abc"
    assert context.char_count == 3
    with pytest.raises(ValidationError):
        SemanticContext(rendered="abc", used_chars=2, char_budget=10)


def test_analysis_response_preserves_legacy_payload_and_validates_v2_fields():
    base = {
        "is_sql_translatable": True,
        "query_analysis": "select id",
        "explanation": "schema contains the table",
        "sql_query": "SELECT customer_id FROM customers",
        "tables_used": ["customers"],
        "missing_information": [],
        "ambiguities": [],
        "table_descriptions": [],
        "column_descriptions": [],
        "instructions_comments": [],
        "confidence": 90,
    }
    legacy = AnalysisResponse.model_validate(base)
    assert legacy.semantic_intent is None
    v2 = AnalysisResponse.model_validate({
        **base,
        "semantic_intent": SemanticIntent(
            projections=(_projection(),), confidence=0.9,
        ).model_dump(),
        "self_check": AnalysisSelfCheck(
            projection_covered=True,
        ).model_dump(),
    })
    assert v2.self_check.projection_covered is True


def test_analysis_response_rejects_inconsistent_v2_operation_and_sql_state():
    base = {
        "is_sql_translatable": True,
        "query_analysis": "insert",
        "explanation": "write",
        "sql_query": "SELECT 1",
        "tables_used": [],
        "missing_information": [],
        "ambiguities": [],
        "table_descriptions": [],
        "column_descriptions": [],
        "instructions_comments": [],
        "confidence": 90,
        "semantic_intent": {"operation": "insert", "confidence": 0.9},
    }
    with pytest.raises(ValidationError, match="operation"):
        AnalysisResponse.model_validate(base)
    with pytest.raises(ValidationError, match="non-translatable"):
        AnalysisResponse.model_validate({**base, "semantic_intent": None,
                                         "is_sql_translatable": False})
