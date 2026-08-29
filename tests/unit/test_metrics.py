"""指标知识层的单元测试（docs/11 §11.4、§11.5）。"""

import json

import pytest

from api.metrics.extractor import _parse_metrics_json, chunk_document
from api.metrics.models import Metric, MetricCaliber
from api.metrics.retriever import format_metric_context
from api.metrics.store import _metric_id, _document

pytestmark = pytest.mark.unit


def _sample_metrics():
    return [
        Metric(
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
                    sql_template="SELECT COUNT(DISTINCT user_id) FROM page_view WHERE view_date = :date",
                    referenced_columns=["page_view.user_id", "page_view.view_date"],
                    is_default=False,
                ),
            ],
        )
    ]


class TestChunkDocument:
    def test_markdown_header_split(self):
        text = "# 指标库\n\n## 日活\n登录口径...\n\n## 转化率\n下单...\n"
        chunks = chunk_document(text)
        assert len(chunks) == 3  # 一个开头标题 + 两个指标

    def test_blank_line_fallback(self):
        text = "paragraph one\n\nparagraph two\n\nparagraph three"
        chunks = chunk_document(text)
        assert len(chunks) == 3

    def test_empty(self):
        assert chunk_document("") == []


class TestParseMetricsJson:
    def test_valid(self):
        payload = {"metrics": [{
            "name": "DAU", "synonyms": [], "description": "d",
            "calibers": [{"name": "c", "definition": "d", "formula": "f",
                          "sql_template": "s", "referenced_columns": [], "is_default": True}],
        }]}
        metrics = _parse_metrics_json(json.dumps(payload))
        assert len(metrics) == 1
        assert metrics[0].name == "DAU"

    def test_markdown_fence(self):
        payload = {"metrics": []}
        metrics = _parse_metrics_json("```json\n" + json.dumps(payload) + "\n```")
        assert metrics == []

    def test_bad_json_empty(self):
        assert _parse_metrics_json("not json") == []

    def test_missing_name_skipped(self):
        payload = {"metrics": [{"description": "no name"}]}
        assert _parse_metrics_json(json.dumps(payload)) == []

    def test_default_caliber_is_derived_from_marked_caliber(self):
        payload = {"metrics": [{
            "name": "DAU",
            "calibers": [
                {"name": "login", "is_default": True},
                {"name": "browse", "is_default": False},
            ],
        }]}
        metrics = _parse_metrics_json(json.dumps(payload))
        assert metrics[0].default_caliber == "login"


class TestFormatMetricContext:
    def test_builds_block(self):
        ctx = format_metric_context([{
            "name": "日活 (DAU)", "description": "一天内活跃的唯一用户数",
            "synonyms": ["DAU"], "default_caliber": "登录口径",
            "calibers": [{
                "name": "登录口径", "definition": "按登录人数计算",
                "formula": "COUNT(DISTINCT user_id)", "sql_template": "SELECT ...",
                "referenced_columns": ["login_log.user_id"], "is_default": True,
            }],
        }])
        assert ctx is not None
        assert "<metric_context>" in ctx
        assert "日活 (DAU)" in ctx
        assert "登录口径" in ctx
        assert "口径" in ctx
        assert "默认口径: 登录口径" in ctx

    def test_none_when_empty(self):
        assert format_metric_context([]) is None


class TestStoreHelpers:
    def test_metric_id_deterministic(self):
        assert _metric_id("DAU") == _metric_id("DAU")
        assert _metric_id("DAU") != _metric_id("MAU")

    def test_document_includes_synonyms_and_calibers(self):
        metric = _sample_metrics()[0]
        doc = _document(metric)
        assert "日活 (DAU)" in doc
        assert "DAU" in doc
        assert "登录口径" in doc
        assert "浏览口径" in doc
