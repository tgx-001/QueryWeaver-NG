"""Online pipeline acceptance tests for the P0 governance boundary."""

from collections import deque
from types import SimpleNamespace

import pytest

from api.core import text2sql


pytestmark = pytest.mark.integration


class _Loader:
    calls = []
    should_fail = False

    @staticmethod
    def is_schema_modifying_query(sql_query):
        return False, ""

    @classmethod
    def execute_sql_query(cls, sql_query, db_url):
        cls.calls.append(sql_query)
        if cls.should_fail:
            raise RuntimeError("synthetic execution failure")
        return [{"value": 1}]

    @staticmethod
    async def refresh_graph_schema(graph_id, db_url, db=None):
        return True, "ok"


class _AnalysisAgent:
    answers = deque()

    def __init__(self, *args, **kwargs):
        pass

    async def get_analysis(self, *args, **kwargs):
        return self.answers.popleft()

    def remember_failed_analysis(self, answer):
        pass


class _RelevancyAgent:
    def __init__(self, *args, **kwargs):
        pass

    async def get_answer(self, *args, **kwargs):
        return {"status": "On-topic", "reason": "", "suggestions": []}


class _FollowUpAgent:
    def __init__(self, *args, **kwargs):
        pass

    async def generate_follow_up_question(self, *args, **kwargs):
        return "clarify"


def _chat():
    return SimpleNamespace(
        chat=["show users"],
        result=[],
        instructions=None,
        custom_api_key=None,
        custom_model=None,
        use_user_rules=True,
        use_memory=False,
        request_id="governance-request",
    )


async def _collect(generator):
    events = []
    final = None
    async for event in generator:
        if isinstance(event, text2sql._Final):
            final = event.value
        else:
            events.append(event)
    return events, final


@pytest.fixture
def patch_pipeline(monkeypatch):
    async def fake_find(*args, **kwargs):
        return [["users", "users", "Foreign keys: []", []]]

    async def fake_db_description(*args, **kwargs):
        return "users database", "postgresql://localhost/db"

    async def fake_format(*args, **kwargs):
        return "answer"

    async def fake_user_rules(*args, **kwargs):
        return ""

    monkeypatch.setattr(text2sql, "find", fake_find)
    monkeypatch.setattr(text2sql, "get_db_description", fake_db_description)
    monkeypatch.setattr(text2sql, "get_user_rules", fake_user_rules)
    monkeypatch.setattr(text2sql, "get_database_type_and_loader", lambda url: ("postgresql", _Loader))
    monkeypatch.setattr(text2sql, "AnalysisAgent", _AnalysisAgent)
    monkeypatch.setattr(text2sql, "RelevancyAgent", _RelevancyAgent)
    monkeypatch.setattr(text2sql, "FollowUpAgent", _FollowUpAgent)
    monkeypatch.setattr(text2sql, "format_ai_response", fake_format)
    # These tests exercise the legacy generator and inject every dependency.
    # Local rollout flags from .env must not redirect them to Pipeline V2 or
    # trigger a real metric embedding request.
    monkeypatch.setattr(text2sql.Config, "PIPELINE_V2_ENABLED", False)
    monkeypatch.setattr(text2sql.Config, "METRICS_ENABLED", False)
    _Loader.calls = []
    _Loader.should_fail = False


@pytest.mark.asyncio
async def test_enforce_rejects_before_loader(patch_pipeline, monkeypatch):
    from api.config import Config

    _AnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 123456",
        "confidence": 0.9,
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_ENABLED", True)
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MODE", "enforce")
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MAX_QUERY_LENGTH", 5)

    events, result = await _collect(text2sql.run_query("u", "g", _chat()))

    governance = next(event for event in events if event["type"] == "sql_governance")
    assert governance["status"] == "rejected"
    assert governance["request_id"] == "governance-request"
    assert result.error_message == "SQL governance policy rejected the query"
    assert _Loader.calls == []


@pytest.mark.asyncio
async def test_observe_emits_event_but_keeps_legacy_execution(patch_pipeline, monkeypatch):
    from api.config import Config

    _AnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 123456",
        "confidence": 0.9,
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_ENABLED", True)
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MODE", "observe")
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MAX_QUERY_LENGTH", 5)

    events, result = await _collect(text2sql.run_query("u", "g", _chat()))

    governance = next(event for event in events if event["type"] == "sql_governance")
    assert governance["status"] == "observed"
    assert governance["request_id"] == "governance-request"
    assert result.error_message is None
    assert _Loader.calls == ["SELECT 123456"]


@pytest.mark.asyncio
async def test_disabled_governance_keeps_legacy_event_stream(patch_pipeline, monkeypatch):
    from api.config import Config

    _AnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 1",
        "confidence": 0.9,
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_ENABLED", False)
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MODE", "observe")

    events, result = await _collect(text2sql.run_query("u", "g", _chat()))

    assert all(event.get("type") != "sql_governance" for event in events)
    assert result.error_message is None
    assert _Loader.calls == ["SELECT 1"]


@pytest.mark.asyncio
async def test_healer_candidate_is_governed_again(patch_pipeline, monkeypatch):
    from api.config import Config

    _AnalysisAgent.answers = deque([{
        "is_sql_translatable": True,
        "sql_query": "SELECT 1",
        "confidence": 0.9,
        "missing_information": [],
        "ambiguities": [],
        "explanation": "",
    }])
    _Loader.should_fail = True
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_ENABLED", True)
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MODE", "enforce")
    monkeypatch.setattr(Config, "SQL_GOVERNANCE_MAX_QUERY_LENGTH", 20)

    phases = []
    original_governance = text2sql._governance_decision

    def recording_governance(sql, db_type, *, phase):
        phases.append(phase)
        return original_governance(sql, db_type, phase=phase)

    monkeypatch.setattr(text2sql, "_governance_decision", recording_governance)

    class FakeHealer:
        def __init__(self, *args, **kwargs):
            pass

        async def heal_and_execute(self, *, execute_sql_func, **kwargs):
            try:
                execute_sql_func("SELECT this_candidate_is_too_long")
            except Exception as exc:  # governance must reject this callback
                return {"success": False, "attempts": 1, "final_error": str(exc)}
            return {
                "success": True,
                "attempts": 1,
                "sql_query": "SELECT this_candidate_is_too_long",
                "query_results": [],
            }

    monkeypatch.setattr(text2sql, "HealerAgent", FakeHealer)
    events, result = await _collect(text2sql.run_query("u", "g", _chat()))

    assert "generated" in phases
    assert "healed" in phases
    assert _Loader.calls == ["SELECT 1"]
    assert result.error_message is not None
