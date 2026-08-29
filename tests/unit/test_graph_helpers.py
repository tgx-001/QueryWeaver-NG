"""检索层纯辅助函数的单元测试（docs/04 §4.3、05 §5.5）。"""

from types import SimpleNamespace

import pytest

from api.core import pipeline
from api.core.pipeline import resolve_graph_name
from api.core.schema_loader import list_databases
from api import graph as graph_module
from api.graph import apply_schema_budget, merge_table_results, normalize_descriptions

pytestmark = pytest.mark.unit


def _row(name, desc="d", fk="[]", cols=None):
    return [name, desc, fk, cols or []]


class TestMergeTableResults:
    def test_preserves_order_and_dedupes(self):
        prev = [_row("a"), _row("b")]
        new = [_row("b"), _row("c")]
        merged = merge_table_results(prev, new)
        assert [t[0] for t in merged] == ["a", "b", "c"]

    def test_merges_same_table_columns_case_insensitively(self):
        prev = [_row(
            "Match", desc="match description",
            cols=[
                {"columnName": "id", "keyType": "PRIMARY KEY"},
                {"columnName": "away_team_goal"},
            ],
        )]
        new = [_row(
            "match", desc="",
            cols=[
                {"columnName": "ID", "description": "duplicate"},
                {"columnName": "season"},
                {"columnName": "league_id"},
            ],
        )]

        merged = merge_table_results(prev, new)

        assert [row[0] for row in merged] == ["Match"]
        assert merged[0][1] == "match description"
        assert [column["columnName"] for column in merged[0][3]] == [
            "id", "away_team_goal", "season", "league_id",
        ]

    def test_normalizes_new_entries_only(self):
        prev = [_row("a", fk="Foreign keys: []")]
        new = [_row("c", fk='[{"constraint_name":"fk1"}]')]
        merged = merge_table_results(prev, new)
        # 已有条目不被改动（不会出现双重前缀）
        assert merged[0][2] == "Foreign keys: []"
        # 新条目只会被加上一次前缀
        assert merged[1][2] == 'Foreign keys: [{"constraint_name":"fk1"}]'

    def test_does_not_double_prefix(self):
        # prev 条目已有前缀；重新合并不得再加前缀
        prev = [_row("a", fk="Foreign keys: []")]
        merged = merge_table_results(prev, [])
        assert merged[0][2] == "Foreign keys: []"

    def test_empty_inputs(self):
        assert merge_table_results([], []) == []


class TestApplySchemaBudget:
    def test_annotates_new_tables(self):
        tables = [_row("a"), _row("b", desc="desc b")]
        out, truncated = apply_schema_budget(tables, mark_new=["b"], round_no=2)
        assert "(newly discovered, round 2)" in out[1][1]
        assert truncated is False

    def test_truncates(self):
        tables = [_row(f"t{i}") for i in range(5)]
        out, truncated = apply_schema_budget(tables, max_tables=3)
        assert len(out) == 3
        assert truncated is True
        assert [t[0] for t in out] == ["t0", "t1", "t2"]


class TestNormalizeDescriptions:
    def test_string_to_list(self):
        answer = {"table_descriptions": "orders, shipments", "column_descriptions": ""}
        used = set()
        result = normalize_descriptions(answer, used)
        assert result == {"tables": ["orders", "shipments"], "columns": []}

    def test_dedupes_within_and_across(self):
        answer = {"table_descriptions": ["orders", "Orders"], "column_descriptions": ["orders"]}
        used = set()
        result = normalize_descriptions(answer, used)
        assert result["tables"] == ["orders"]
        assert result["columns"] == []  # "orders" already used by tables

    def test_truncates_to_five(self):
        answer = {"table_descriptions": [f"t{i}" for i in range(8)], "column_descriptions": []}
        result = normalize_descriptions(answer, set())
        assert len(result["tables"]) == 5

    def test_none_when_empty(self):
        assert normalize_descriptions({"table_descriptions": [], "column_descriptions": []}, set()) is None

    def test_invalid_input_none(self):
        assert normalize_descriptions({"table_descriptions": 123}, set()) is None


@pytest.mark.asyncio
async def test_find_falls_back_from_rewrite_to_raw_question_then_small_schema(monkeypatch):
    # This test exercises the legacy facade fallback contract explicitly;
    # local rollout settings may enable Schema Retrieval V2 by default.
    monkeypatch.setattr(graph_module.Config, "SCHEMA_RETRIEVAL_V2_ENABLED", False)
    stores = SimpleNamespace()
    recall_calls = []

    async def broken_rewrite(*_args):
        raise RuntimeError("api_key=must-not-leak")

    async def empty_recall(_stores, _graph_id, table_descs, column_descs, _top_k):
        recall_calls.append((list(table_descs), list(column_descs)))
        return []

    async def complete_schema(_stores, graph_id, max_tables):
        assert graph_id == "g"
        assert max_tables == graph_module.Config.FULL_SCHEMA_FALLBACK_MAX_TABLES
        return [_row("orders")]

    monkeypatch.setattr(graph_module, "resolve_stores", lambda _db: stores)
    monkeypatch.setattr(graph_module, "_llm_describe", broken_rewrite)
    monkeypatch.setattr(graph_module, "_vector_recall", empty_recall)
    monkeypatch.setattr(
        graph_module, "_fetch_complete_schema_for_small_database", complete_schema,
    )

    rows = await graph_module.find("g", ["show orders"], db=stores)

    assert rows == [_row("orders")]
    assert recall_calls == [([], []), (["show orders"], [])]


@pytest.mark.asyncio
async def test_complete_schema_fallback_rejects_large_database(monkeypatch):
    class Neo4j:
        async def run(self, _query, **_kwargs):
            return [{"name": f"t{index}"} for index in range(4)]

    details_called = False

    async def details(*_args):
        nonlocal details_called
        details_called = True
        return []

    monkeypatch.setattr(graph_module, "_fetch_table_details", details)
    rows = await graph_module._fetch_complete_schema_for_small_database(
        SimpleNamespace(neo4j=Neo4j()), "g", 3,
    )

    assert rows == []
    assert details_called is False


@pytest.mark.asyncio
async def test_fetch_table_details_restores_requested_relevance_order():
    class Neo4j:
        @staticmethod
        async def run(_query, **_kwargs):
            return [
                {"name": "a", "description": "a", "foreign_keys": "[]", "columns": []},
                {"name": "b", "description": "b", "foreign_keys": "[]", "columns": []},
            ]

    rows = await graph_module._fetch_table_details(
        SimpleNamespace(neo4j=Neo4j()), "g", ["b", "a"],
    )

    assert [row[0] for row in rows] == ["b", "a"]


class TestGraphNameResolution:
    @pytest.mark.asyncio
    async def test_private_graph_wins_when_name_matches_demo_prefix(self, monkeypatch):
        class FakeNeo4j:
            @staticmethod
            async def database_exists(graph_id):
                return graph_id == "alice_chinook"

        monkeypatch.setattr(pipeline, "GENERAL_PREFIX", "chinook")

        resolved = await resolve_graph_name(
            "alice", "chinook", db=SimpleNamespace(neo4j=FakeNeo4j())
        )

        assert resolved == "alice_chinook"

    @pytest.mark.asyncio
    async def test_public_graph_is_used_when_no_private_collision(self, monkeypatch):
        class FakeNeo4j:
            @staticmethod
            async def database_exists(_graph_id):
                return False

        monkeypatch.setattr(pipeline, "GENERAL_PREFIX", "chinook")

        resolved = await resolve_graph_name(
            "alice", "chinook", db=SimpleNamespace(neo4j=FakeNeo4j())
        )

        assert resolved == "chinook"

    @pytest.mark.asyncio
    async def test_database_list_deduplicates_private_demo_name_collision(self):
        class FakeNeo4j:
            @staticmethod
            async def list_graph_ids():
                return ["alice_chinook", "chinook"]

        graphs = await list_databases(
            "alice", "chinook", db=SimpleNamespace(neo4j=FakeNeo4j())
        )

        assert graphs == ["chinook"]
