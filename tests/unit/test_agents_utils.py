"""parse_response 的单元测试（docs/06 §6.2.3、§6.4 缺陷 #5）。"""

import json

import pytest

from api.agents.utils import (
    FALLBACK,
    LEGACY_RETRY_POLICY,
    RetryPolicy,
    model_retry_budget_seconds,
    parse_json_object,
    parse_response,
    retry_policy_for_role,
)
from api.config import Config

pytestmark = pytest.mark.unit


def test_parses_valid_json():
    payload = {
        "is_sql_translatable": True,
        "sql_query": "SELECT 1",
        "confidence": 90,
    }
    result = parse_response(json.dumps(payload))
    assert result["is_sql_translatable"] is True
    assert result["sql_query"] == "SELECT 1"


def test_prefers_last_valid_block():
    response = (
        json.dumps({"is_sql_translatable": False, "sql_query": ""})
        + "\n"
        + json.dumps({"is_sql_translatable": True, "sql_query": "SELECT 2"})
    )
    result = parse_response(response)
    assert result["sql_query"] == "SELECT 2"


def test_fills_missing_fields_from_fallback():
    result = parse_response('{"is_sql_translatable": false, "sql_query": ""}')
    # 每个 FALLBACK 键都存在，下游不会出现 KeyError
    for key in FALLBACK:
        assert key in result
    assert result["confidence"] == 0.0
    assert result["table_descriptions"] == []


def test_bad_json_returns_fallback():
    result = parse_response("not json at all")
    assert result["is_sql_translatable"] is False
    assert result["sql_query"] == ""
    assert result["explanation"] == "Failed to parse response"


def test_empty_response():
    result = parse_response("")
    assert result["is_sql_translatable"] is False


def test_contract_parser_handles_fences_and_braces_inside_strings():
    response = '```json\n{"status":"On-topic","reason":"uses {orders}","suggestions":[]}\n```'
    result = parse_json_object(
        response,
        required_keys=("status", "reason"),
        fallback={"status": "Off-topic", "reason": "fallback", "suggestions": []},
    )
    assert result["status"] == "On-topic"
    assert result["reason"] == "uses {orders}"


def test_contract_parser_rejects_non_object_top_level():
    result = parse_json_object(
        '[{"status":"On-topic"}]',
        required_keys=("status",),
        fallback={"status": "Off-topic"},
    )
    assert result == {"status": "Off-topic"}


def test_stage_retry_policies_are_legacy_compatible_when_disabled(monkeypatch):
    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", False, raising=False)

    assert retry_policy_for_role("relevancy") == LEGACY_RETRY_POLICY
    assert retry_policy_for_role("analysis").total_attempts == 4
    assert retry_policy_for_role("response").backoff_seconds == (1.0, 2.0, 4.0)


def test_stage_retry_policies_use_role_budgets_when_enabled(monkeypatch):
    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True, raising=False)

    assert retry_policy_for_role("relevancy") == RetryPolicy(1, (0.5,))
    assert retry_policy_for_role("analysis") == RetryPolicy(1, (1.0,))
    assert retry_policy_for_role("response") == RetryPolicy(0, ())
    assert retry_policy_for_role("repair") == RetryPolicy(1, (1.0,))
    assert retry_policy_for_role("response_formatter") == RetryPolicy(0, ())


def test_model_retry_budget_can_follow_a_role_policy(monkeypatch):
    monkeypatch.setattr(Config, "STAGE_RETRY_POLICIES_ENABLED", True, raising=False)

    assert model_retry_budget_seconds(20, role="relevancy") == 40.5
    assert model_retry_budget_seconds(20, role="analysis") == 41.0
    # The one-argument API remains the legacy budget for old callers.
    assert model_retry_budget_seconds(20) == 87.0
