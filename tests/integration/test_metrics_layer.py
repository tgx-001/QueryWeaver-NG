"""指标知识层的集成测试（docs/11 §11.4.3、§11.5）。"""

import pytest

from api.config import Config
from api.metrics import find_metrics, format_metric_context, write_metrics
from api.metrics.models import Metric, MetricCaliber


def _metric():
    return Metric(
        name="日活 (DAU)",
        synonyms=["日活跃用户数", "DAU"],
        description="一天内活跃的唯一用户数",
        default_caliber="登录口径",
        calibers=[
            MetricCaliber(
                name="登录口径",
                definition="按当日登录系统的去重用户数计算",
                formula="COUNT(DISTINCT user_id) over login_log",
                sql_template="SELECT COUNT(DISTINCT user_id) FROM login_log WHERE login_date = :date",
                referenced_columns=["login_log.user_id", "login_log.login_date"],
                is_default=True,
            ),
            MetricCaliber(
                name="浏览口径",
                definition="按当日浏览商品页的去重用户数计算",
                formula="COUNT(DISTINCT user_id) over page_view",
                referenced_columns=["page_view.user_id", "page_view.view_date"],
                is_default=False,
            ),
        ],
    )


@pytest.mark.integration
async def test_write_metrics_dual_store(monkeypatch, stores):
    async def fake_embed(text):
        return [0.1, 0.2, 0.3]

    monkeypatch.setattr("api.metrics.store._embed", fake_embed)

    await write_metrics("g", [_metric()], db=stores)

    cyphers = " ".join(call["cypher"] for call in stores.neo4j.calls)
    assert "MERGE (m:Metric" in cyphers
    assert "MERGE (c:MetricCaliber" in cyphers
    assert "HAS_CALIBER" in cyphers
    assert "USES" in cyphers  # 已尝试进行引用解析

    count = await stores.chroma.count(Config.CHROMA_METRICS_COLLECTION, {"graph_id": "g"})
    assert count == 1


@pytest.mark.integration
async def test_find_metrics_recall_and_format(monkeypatch, stores):
    async def fake_embed(text):
        return [0.1, 0.2, 0.3]

    monkeypatch.setattr("api.metrics.store._embed", fake_embed)
    monkeypatch.setattr("api.metrics.retriever._embed_query", fake_embed)

    await write_metrics("g", [_metric()], db=stores)

    stores.neo4j.set_results([{
        "name": "日活 (DAU)",
        "description": "一天内活跃的唯一用户数",
        "synonyms": ["日活跃用户数", "DAU"],
        "default_caliber": "登录口径",
        "calibers": [
            {"name": "登录口径", "definition": "按当日登录系统的去重用户数计算",
             "formula": "COUNT(DISTINCT user_id) over login_log",
             "sql_template": "SELECT COUNT(DISTINCT user_id) FROM login_log WHERE login_date = :date",
             "referenced_columns": ["login_log.user_id"], "is_default": True},
            {"name": "浏览口径", "definition": "按当日浏览商品页的去重用户数计算",
             "formula": "COUNT(DISTINCT user_id) over page_view",
             "sql_template": "", "referenced_columns": ["page_view.user_id"], "is_default": False},
        ],
    }])

    metrics = await find_metrics("g", "查询某天日活", db=stores)
    assert len(metrics) == 1
    assert metrics[0]["name"] == "日活 (DAU)"
    assert len(metrics[0]["calibers"]) == 2

    ctx = format_metric_context(metrics)
    assert ctx is not None
    assert "日活 (DAU)" in ctx
    assert "登录口径" in ctx and "浏览口径" in ctx


@pytest.mark.integration
async def test_find_metrics_empty_on_no_hit(monkeypatch, stores):
    async def fake_embed(text):
        return [0.1, 0.2, 0.3]

    monkeypatch.setattr("api.metrics.retriever._embed_query", fake_embed)
    # 空集合 → 无召回
    assert await find_metrics("g", "no metric here", db=stores) == []


@pytest.mark.integration
async def test_metric_context_injected_into_prompt():
    from api.agents.analysis_agent import AnalysisAgent

    ctx = format_metric_context([{
        "name": "日活 (DAU)", "description": "一天内活跃的唯一用户数",
        "synonyms": ["DAU"], "default_caliber": None,
        "calibers": [
            {"name": "登录口径", "definition": "按登录人数计算", "formula": "f",
             "sql_template": "s", "referenced_columns": [], "is_default": False},
            {"name": "浏览口径", "definition": "按浏览人数计算", "formula": "f",
             "sql_template": "s", "referenced_columns": [], "is_default": False},
        ],
    }])

    agent = AnalysisAgent([], [])
    prompt = agent._build_prompt(
        "查询某天日活", "schema", "db", None, None, "postgresql", None, ctx
    )
    assert "<metric_context>" in prompt
    assert "日活 (DAU)" in prompt
    assert "S6. Metric caliber handling" in prompt
    # 优先级层级中 metric_context 位于权威级别
    assert "<metric_context> (if provided) - Authoritative business metric definitions" in prompt


@pytest.mark.integration
async def test_metrics_disabled_skips_find_metrics(monkeypatch):
    """K0：当 METRICS_ENABLED=false 时，永远不调用 find_metrics（零开销）。"""
    from types import SimpleNamespace

    from api.config import Config
    from api.core import text2sql

    calls = []

    async def spy_find_metrics(*args, **kwargs):
        calls.append(1)
        return []

    class FakeAnalysisAgent:
        def __init__(self, *args, **kwargs):
            pass
        async def get_analysis(self, *args, **kwargs):
            return {
                "is_sql_translatable": True, "sql_query": "SELECT 1", "confidence": 0.5,
                "table_descriptions": [], "column_descriptions": [],
                "missing_information": [], "ambiguities": [], "explanation": "",
            }
        def remember_failed_analysis(self, analysis):
            pass

    class FakeRelevancyAgent:
        def __init__(self, *args, **kwargs):
            pass
        async def get_answer(self, *args, **kwargs):
            return {"status": "On-topic", "reason": "", "suggestions": []}

    class FakeLoader:
        @staticmethod
        def is_schema_modifying_query(sql_query):
            return False, ""
        @staticmethod
        def execute_sql_query(sql_query, db_url):
            return []

    async def fake_find(*args, **kwargs):
        return [["orders", "d", "Foreign keys: []", []]]
    async def fake_db_desc(*args, **kwargs):
        return ("e-commerce", "postgresql://localhost/db")
    async def fake_user_rules(*args, **kwargs):
        return ""
    async def fake_format(*args, **kwargs):
        return "answer"

    monkeypatch.setattr(Config, "METRICS_ENABLED", False)
    monkeypatch.setattr(text2sql, "find_metrics", spy_find_metrics)
    monkeypatch.setattr(text2sql, "find", fake_find)
    monkeypatch.setattr(text2sql, "get_db_description", fake_db_desc)
    monkeypatch.setattr(text2sql, "get_user_rules", fake_user_rules)
    monkeypatch.setattr(text2sql, "get_database_type_and_loader",
                        lambda url: ("postgresql", FakeLoader))
    monkeypatch.setattr(text2sql, "AnalysisAgent", FakeAnalysisAgent)
    monkeypatch.setattr(text2sql, "RelevancyAgent", FakeRelevancyAgent)
    monkeypatch.setattr(text2sql, "format_ai_response", fake_format)

    chat = SimpleNamespace(
        chat=["q"], result=[], instructions=None, custom_api_key=None,
        custom_model=None, use_user_rules=True, use_memory=False,
    )
    async for _event in text2sql.run_query("u", "g", chat):
        pass

    assert calls == []  # 禁用时指标层被完全跳过
