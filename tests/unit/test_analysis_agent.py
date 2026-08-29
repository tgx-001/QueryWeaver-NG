"""AnalysisAgent 契约测试（docs/05 §5.6、06 §6.3-6.4）。"""

import json

import pytest
from pydantic import ValidationError

from api.agents import analysis_agent as analysis_module
from api.agents.analysis_agent import (
    AnalysisAgent,
    AnalysisResponse,
    AnalysisResponseV2,
    _normalize_confidence,
)
from api.agents.utils import (
    LEGACY_RETRY_POLICY,
    MODEL_TOTAL_ATTEMPTS,
    ResponseParseError,
    RetryPolicy,
)
from api.model_errors import ModelTimeoutError

pytestmark = pytest.mark.unit


class TestConfidenceNormalization:
    def test_100_scale_to_01(self):
        assert _normalize_confidence(85) == 0.85

    def test_01_scale_unchanged(self):
        assert _normalize_confidence(0.7) == 0.7

    def test_invalid_zero(self):
        assert _normalize_confidence("garbage") == 0.0
        assert _normalize_confidence(None) == 0.0

    def test_boundary(self):
        assert _normalize_confidence(200) == 1.0
        assert _normalize_confidence(-5) == 0.0


def _build_prompt():
    agent = AnalysisAgent([], [])
    return agent._build_prompt(
        "How many orders were shipped last month?",
        "Table: orders - ...",
        "e-commerce database",
        None,
        None,
        "postgresql",
        None,
    )


class TestPromptContract:
    def test_contains_all_10_plus_instructions_comments(self):
        prompt = _build_prompt()
        for field in [
            "is_sql_translatable",
            "query_analysis",
            "explanation",
            "sql_query",
            "tables_used",
            "missing_information",
            "ambiguities",
            "table_descriptions",
            "column_descriptions",
            "instructions_comments",
            "confidence",
        ]:
            assert field in prompt

    def test_s1_amendment_present(self):
        prompt = _build_prompt()
        assert "table_descriptions" in prompt
        assert "column_descriptions" in prompt
        assert "MUST NOT fabricate them in SQL" in prompt

    def test_few_shot_present(self):
        prompt = _build_prompt()
        assert "Table storing shipment or shipping records of orders" in prompt

    def test_no_python_string_tuple_leak(self):
        # 缺陷 #6：("str" "str") 元组语法不得泄漏进 JSON 示例中
        prompt = _build_prompt()
        assert '("Detailed explanation' not in prompt

    def test_p13_referenced_not_p8(self):
        # 缺陷 #7：评估指南必须写 P1-P13，而不是 P1-P8
        prompt = _build_prompt()
        assert "P1-P13" in prompt
        assert "P1-P8" not in prompt

    def test_strict_json_contract_and_complete_example_present(self):
        prompt = _build_prompt()
        assert "ONE complete JSON object and NOTHING ELSE" in prompt
        assert "Standard complete example" in prompt
        assert '"is_sql_translatable":true' in prompt


def _valid_analysis_payload(sql_query="SELECT COUNT(*) FROM orders;"):
    return {
        "is_sql_translatable": True,
        "query_analysis": "Count orders.",
        "explanation": "The orders table contains the requested records.",
        "sql_query": sql_query,
        "tables_used": ["orders"],
        "missing_information": [],
        "ambiguities": [],
        "table_descriptions": [],
        "column_descriptions": [],
        "instructions_comments": [],
        "confidence": 90,
    }


def _non_translatable_analysis_payload(*, table_descriptions=None,
                                       column_descriptions=None):
    """Return a complete valid response for the v2 contract-retry tests."""
    return {
        "is_sql_translatable": False,
        "query_analysis": "The supplied schema is insufficient.",
        "explanation": "More schema information is required.",
        "sql_query": "",
        "tables_used": [],
        "missing_information": [],
        "ambiguities": [],
        "table_descriptions": table_descriptions or [],
        "column_descriptions": column_descriptions or [],
        "instructions_comments": [],
        "confidence": 20,
    }


def _use_one_retry_policy(monkeypatch):
    """Make provider-call counts independent of the developer's .env."""
    monkeypatch.setattr(
        analysis_module,
        "retry_policy_for_role",
        lambda _role: RetryPolicy(1, (0.0,)),
    )


def _use_legacy_retry_policy(monkeypatch):
    """Keep legacy retry-count assertions independent of the local .env."""
    monkeypatch.setattr(
        analysis_module,
        "retry_policy_for_role",
        lambda _role: LEGACY_RETRY_POLICY,
    )


@pytest.mark.asyncio
async def test_analysis_retries_format_error_with_feedback_and_backoff(monkeypatch):
    _use_legacy_retry_policy(monkeypatch)
    responses = ["not json"] * (MODEL_TOTAL_ATTEMPTS - 1) + [
        json.dumps(_valid_analysis_payload())
    ]
    calls = []
    delays = []

    async def fake_completion(messages, *_args, **kwargs):
        calls.append(([dict(message) for message in messages], dict(kwargs)))
        return responses.pop(0)

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(analysis_module, "run_completion", fake_completion)
    monkeypatch.setattr(analysis_module.asyncio, "sleep", fake_sleep)

    agent = AnalysisAgent([], [])
    result = await agent.get_analysis(
        "How many orders?", [["orders", "Orders", "[]", []]],
        "e-commerce database", database_type="mysql",
    )

    assert result["sql_query"] == "SELECT COUNT(*) FROM orders;"
    assert len(calls) == MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]
    assert all(call[1]["application_retries"] is False for call in calls)
    assert all(call[1]["response_format"] is analysis_module.AnalysisResponse for call in calls)
    assert "failed JSON schema validation" in calls[1][0][-1]["content"]


@pytest.mark.asyncio
async def test_analysis_raises_after_request_retry_budget(monkeypatch):
    _use_legacy_retry_policy(monkeypatch)
    calls = []
    delays = []

    async def failing_completion(*_args, **_kwargs):
        calls.append(True)
        raise ModelTimeoutError()

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(analysis_module, "run_completion", failing_completion)
    monkeypatch.setattr(analysis_module.asyncio, "sleep", fake_sleep)

    agent = AnalysisAgent([], [])
    with pytest.raises(ModelTimeoutError):
        await agent.get_analysis(
            "How many orders?", [["orders", "Orders", "[]", []]],
            "e-commerce database", database_type="mysql",
        )

    assert len(calls) == MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]


@pytest.mark.asyncio
async def test_analysis_parse_failure_raises_without_fabricating_sql(monkeypatch):
    _use_legacy_retry_policy(monkeypatch)
    calls = []
    delays = []

    async def malformed_completion(*_args, **_kwargs):
        calls.append(True)
        return "not json"

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(analysis_module, "run_completion", malformed_completion)
    monkeypatch.setattr(analysis_module.asyncio, "sleep", fake_sleep)

    agent = AnalysisAgent([], [])
    with pytest.raises(ResponseParseError, match="JSON schema validation"):
        await agent.get_analysis(
            "How many orders?", [["orders", "Orders", "[]", []]],
            "e-commerce database", database_type="mysql",
        )

    assert len(calls) == MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]


def test_analysis_v2_prompt_documents_schema_and_business_gap_contract():
    agent = AnalysisAgent([], [], prompt_version="analysis-v2")
    prompt = agent._build_prompt(
        "How many orders were shipped?",
        "Table: orders - Orders\n  - id (INT): order identifier",
        "e-commerce database",
        None,
        None,
        "mysql",
        None,
        prompt_version="analysis-v2",
    )

    assert "Schema-gap example" in prompt
    assert '"table_descriptions":["Table storing shipment or shipping records for orders"]' in prompt
    assert "Business-gap contrast example" in prompt
    normalized_prompt = " ".join(prompt.casefold().split())
    assert "both description arrays empty" in normalized_prompt
    assert "return at most 5 table descriptions and 5 column descriptions" in normalized_prompt
    assert "no more than 240 characters" in normalized_prompt
    assert "one complete json object" in normalized_prompt
    assert "unlikely_relevant_tables" in normalized_prompt
    assert "up to 3 table names" in normalized_prompt
    assert "soft-pruning hint" in normalized_prompt
    assert "must not overlap" in normalized_prompt
    assert '"untranslatable_reason":"schema_gap"' in normalized_prompt
    assert '"untranslatable_reason":"business_ambiguity"' in normalized_prompt
    assert '"unlikely_relevant_tables":[]' in normalized_prompt


def test_analysis_v2_prompt_preserves_authoritative_formula_and_single_metric_projection():
    agent = AnalysisAgent([], [], prompt_version="analysis-v2")
    prompt = agent._build_prompt(
        "What is the percentage deviation of Group A compared with Group B?",
        "Table: observations - group_code, record_id",
        "generic observations database",
        "percentage = DIVIDE(COUNT(Group A), COUNT(Group B)); return the percentage only.",
        None,
        "mysql",
        None,
        prompt_version="analysis-v2",
    )

    normalized_prompt = " ".join(prompt.casefold().split())
    assert "authoritative formula and metric semantics" in normalized_prompt
    assert "treat that definition as binding business logic" in normalized_prompt
    assert "do not reinterpret words such as \"deviation\", \"difference\"" in normalized_prompt
    assert "apply multiplication by 100 only when the requested result is a percentage/percent metric" in normalized_prompt
    assert "project only that metric" in normalized_prompt
    assert "do not add a winner/loser, group label" in normalized_prompt
    assert "what is the percentage deviation of group a compared with group b" in normalized_prompt
    assert "percentage = divide(count(group a), count(group b))" in normalized_prompt
    assert "100.0 * count(group a) / nullif(count(group b), 0)" in normalized_prompt
    assert "(count(group a) - count(group b)) / count(group b)" in normalized_prompt
    assert "returning the ratio together with a derived `winner`/group label" in normalized_prompt
    assert "produce exactly one json object and nothing else" in normalized_prompt


def test_analysis_response_defaults_soft_pruning_field_for_legacy_v1_payload():
    # Legacy v1 providers omit the migration-only field; native Pydantic
    # structured output must fill it without rejecting the response.
    parsed = AnalysisResponse.model_validate(_valid_analysis_payload())
    assert parsed.unlikely_relevant_tables == []


def test_analysis_response_accepts_soft_pruning_hint():
    payload = _valid_analysis_payload()
    payload.update({
        "is_sql_translatable": False,
        "sql_query": "",
        "table_descriptions": ["Table storing shipments"],
        "unlikely_relevant_tables": ["audit_log", "events"],
    })
    parsed = AnalysisResponse.model_validate(payload)
    assert parsed.unlikely_relevant_tables == ["audit_log", "events"]


def test_analysis_v2_reason_contract_distinguishes_schema_and_business_gaps():
    schema_gap = _non_translatable_analysis_payload(
        table_descriptions=["Table storing shipment records"],
    )
    schema_gap["untranslatable_reason"] = "schema_gap"
    assert AnalysisResponseV2.model_validate(schema_gap).untranslatable_reason == "schema_gap"

    business_gap = _non_translatable_analysis_payload()
    business_gap.update({
        "untranslatable_reason": "business_ambiguity",
        "missing_information": ["metric caliber"],
    })
    assert AnalysisResponseV2.model_validate(business_gap).untranslatable_reason == "business_ambiguity"


@pytest.mark.parametrize("reason", ["business_ambiguity", "unsupported", "model_uncertain"])
def test_analysis_v2_non_schema_reasons_reject_retrieval_descriptions(reason):
    payload = _non_translatable_analysis_payload(
        table_descriptions=["Table storing something"],
    )
    payload["untranslatable_reason"] = reason
    with pytest.raises(ValidationError):
        AnalysisResponseV2.model_validate(payload)


def test_analysis_v2_translatable_requires_null_reason():
    payload = _valid_analysis_payload()
    payload["untranslatable_reason"] = "model_uncertain"
    with pytest.raises(ValidationError):
        AnalysisResponseV2.model_validate(payload)


@pytest.mark.asyncio
async def test_analysis_v2_contract_gap_gets_exactly_one_correction_retry(monkeypatch):
    _use_one_retry_policy(monkeypatch)
    responses = [
        json.dumps(_non_translatable_analysis_payload()),
        json.dumps(_non_translatable_analysis_payload(
            table_descriptions=["Table storing shipment records for orders"],
        )),
    ]
    calls = []
    delays = []

    async def fake_completion(messages, *_args, **kwargs):
        calls.append(([dict(message) for message in messages], dict(kwargs)))
        return responses.pop(0)

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(analysis_module, "run_completion", fake_completion)
    monkeypatch.setattr(analysis_module.asyncio, "sleep", fake_sleep)

    agent = AnalysisAgent([], [], prompt_version="analysis-v2")
    result = await agent.get_analysis(
        "How many orders were shipped?",
        [["orders", "Orders", "[]", []]],
        "e-commerce database",
        database_type="mysql",
    )

    assert len(calls) == 2
    assert result["is_sql_translatable"] is False
    assert result["table_descriptions"] == [
        "Table storing shipment records for orders"
    ]
    assert delays == [0.0]
    assert "schema-gap contract recheck" in calls[1][0][-1]["content"]
    assert all(call[1]["application_retries"] is False for call in calls)
    assert all(call[1]["response_format"] is analysis_module.AnalysisResponseV2
               for call in calls)


@pytest.mark.asyncio
async def test_analysis_v2_empty_contract_after_correction_is_returned_once(monkeypatch):
    _use_one_retry_policy(monkeypatch)
    response = json.dumps(_non_translatable_analysis_payload())
    calls = []
    delays = []

    async def fake_completion(messages, *_args, **_kwargs):
        calls.append([dict(message) for message in messages])
        return response

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(analysis_module, "run_completion", fake_completion)
    monkeypatch.setattr(analysis_module.asyncio, "sleep", fake_sleep)

    agent = AnalysisAgent([], [], prompt_version="analysis-v2")
    result = await agent.get_analysis(
        "Which metric should the business use?",
        [["orders", "Orders", "[]", []]],
        "e-commerce database",
        database_type="mysql",
    )

    assert len(calls) == 2
    assert result["is_sql_translatable"] is False
    assert result["table_descriptions"] == []
    assert result["column_descriptions"] == []
    assert delays == [0.0]


@pytest.mark.asyncio
async def test_analysis_v1_does_not_use_schema_contract_correction(monkeypatch):
    response = json.dumps(_non_translatable_analysis_payload())
    calls = []

    async def fake_completion(messages, *_args, **_kwargs):
        calls.append([dict(message) for message in messages])
        return response

    monkeypatch.setattr(analysis_module, "run_completion", fake_completion)

    agent = AnalysisAgent([], [], prompt_version="analysis-v1")
    result = await agent.get_analysis(
        "Which metric should the business use?",
        [["orders", "Orders", "[]", []]],
        "e-commerce database",
        database_type="mysql",
    )

    assert len(calls) == 1
    assert result["is_sql_translatable"] is False
    assert result["table_descriptions"] == []
