"""Unit tests for evidence-preserving fusion and topology-aware budgeting."""

import pytest

from api.retrieval import (
    ConnectorPath,
    RankedSchemaResult,
    RankedTable,
    RetrievalEvidence,
    gate_hits,
    select_topology_aware,
    weighted_rrf,
)
from api.retrieval.service import _apply_prompt_budget
from api.config import Config

pytestmark = pytest.mark.unit


def _hit(name, route, source, rank, similarity=None, column_name=None):
    return RetrievalEvidence(
        table_name=name,
        column_name=column_name,
        route=route,
        source_id=source,
        rank=rank,
        similarity=similarity,
    )


def test_gate_keeps_recall_floor_then_applies_similarity():
    hits = [
        _hit("a", "table_vector", "q", 1, 0.9),
        _hit("b", "table_vector", "q", 2, 0.4),
        _hit("c", "table_vector", "q", 3, 0.3),
    ]
    selected = gate_hits(
        hits, minimum_similarity=0.8, minimum_seeds=2, maximum_seeds=6,
    )
    assert [item.table_name for item in selected] == ["a", "b"]


def test_weighted_rrf_rewards_cross_route_support_and_stable_ties():
    ranked = weighted_rrf(
        [
            _hit("orders", "table_vector", "t0", 1),
            _hit("customers", "table_vector", "t0", 2),
            _hit("orders", "column_parent", "c0", 2),
        ],
        weights={"table_vector": 1.0, "column_parent": 0.9},
        rrf_k=10,
    )
    assert [item.table_name for item in ranked] == ["orders", "customers"]
    assert {item.route for item in ranked[0].evidence} == {
        "table_vector", "column_parent",
    }


def test_weighted_rrf_does_not_count_duplicate_parent_columns_twice():
    ranked = weighted_rrf(
        [
            _hit("orders", "column_parent", "column-query-0", 1, column_name="id"),
            _hit("orders", "column_parent", "column-query-0", 4, column_name="status"),
        ],
        weights={"column_parent": 1.0},
        rrf_k=10,
    )

    assert len(ranked) == 1
    assert ranked[0].score == pytest.approx(1 / 11)
    assert len(ranked[0].evidence) == 2
    assert ranked[0].matched_columns == ("id", "status")


def test_ranked_schema_metadata_rejects_unsafe_column_identifiers():
    result = RankedSchemaResult(
        ranked_tables=[RankedTable(
            table_name="orders",
            score=1.0,
            matched_columns=("id", "SELECT secret", "status;drop"),
        )],
        protected_columns_by_table={
            "orders": ("id", "status;drop", "name"),
        },
    )

    metadata = result.safe_metadata()
    assert metadata["ranked_tables"][0]["matched_columns"] == ["id"]
    assert metadata["protected_column_refs"] == ["orders.id", "orders.name"]


def test_topology_budget_keeps_required_connector():
    ranked = [
        RankedTable(table_name="orders", score=1.0),
        RankedTable(table_name="products", score=0.9),
        RankedTable(table_name="noise", score=0.8),
    ]
    path = ConnectorPath(
        source_anchor="orders",
        target_anchor="products",
        table_path=("orders", "order_items", "products"),
        edge_count=2,
    )
    selected, paths, truncated = select_topology_aware(
        ranked,
        [path],
        max_tables=3,
        max_anchors=3,
        max_connectors=1,
    )
    assert [item.table_name for item in selected] == [
        "orders", "products", "order_items",
    ]
    assert selected[-1].roles == ("connector",)
    assert paths == [path]
    assert truncated is True


def test_topology_budget_does_not_require_unrelated_anchors_to_connect():
    selected, paths, _ = select_topology_aware(
        [
            RankedTable(table_name="a", score=1.0),
            RankedTable(table_name="b", score=0.8),
        ],
        [],
        max_tables=2,
        max_anchors=2,
        max_connectors=0,
    )
    assert [item.table_name for item in selected] == ["a", "b"]
    assert paths == []


def test_topology_budget_retains_protected_replan_table_and_adds_new_anchor():
    selected, _paths, _truncated = select_topology_aware(
        [
            RankedTable(table_name="fresh_high", score=1.0),
            RankedTable(table_name="fresh_second", score=0.9),
            RankedTable(table_name="existing", score=0.1),
        ],
        [],
        max_tables=3,
        max_anchors=2,
        max_connectors=0,
        protected_table_names=["existing"],
    )
    assert [item.table_name for item in selected] == ["existing", "fresh_high"]


def test_topology_budget_replan_reserves_fresh_anchor_when_existing_fill_anchor_limit():
    """A replan should admit fresh evidence when existing anchors fill max_anchors."""

    existing = [
        RankedTable(table_name=f"existing_{index}", score=1.0 - index * 0.01)
        for index in range(6)
    ]
    ranked = existing + [RankedTable(table_name="fresh_anchor", score=0.1)]

    selected, paths, truncated = select_topology_aware(
        ranked,
        [],
        max_tables=10,
        max_anchors=6,
        max_connectors=0,
        protected_table_names=[item.table_name for item in existing],
        min_new_anchors=1,
    )

    assert paths == []
    assert truncated is False
    assert [item.table_name for item in selected] == [
        *(item.table_name for item in existing),
        "fresh_anchor",
    ]
    assert sum("anchor" in item.roles for item in selected) == 7


def test_topology_budget_initial_selection_is_unchanged_without_fresh_quota():
    """The default min_new_anchors=0 keeps the historical initial behavior."""

    ranked = [
        RankedTable(table_name=f"existing_{index}", score=1.0 - index * 0.01)
        for index in range(6)
    ] + [RankedTable(table_name="fresh_anchor", score=0.1)]

    selected, _paths, _truncated = select_topology_aware(
        ranked,
        [],
        max_tables=10,
        max_anchors=6,
        max_connectors=0,
        protected_table_names=[f"existing_{index}" for index in range(6)],
    )

    assert [item.table_name for item in selected] == [
        f"existing_{index}" for index in range(6)
    ]


def test_prompt_budget_is_strict_and_fair_to_later_tables(monkeypatch):
    monkeypatch.setattr(Config, "SCHEMA_MAX_CONTEXT_CHARS", 600)
    monkeypatch.setattr(Config, "SCHEMA_MAX_COLUMNS_TOTAL", 20)
    rows = [
        [
            "wide_first", "D" * 120_850, "Foreign keys: " + ("F" * 20_000),
            [
                {
                    "columnName": f"column_{index}",
                    "description": "C" * 20_000,
                    "dataType": "varchar(255)",
                    "keyType": "PRIMARY KEY" if index == 0 else "",
                }
                for index in range(15)
            ],
        ],
        [
            "later_table", "later description", "Foreign keys: []",
            [{"columnName": "later_id", "keyType": "PRIMARY KEY"}],
        ],
    ]

    compact, truncated = _apply_prompt_budget(rows, set())

    import json
    assert truncated is True
    assert len(json.dumps(compact, ensure_ascii=False, default=str)) <= 600
    assert [row[0] for row in compact] == ["wide_first", "later_table"]
    assert any(column["columnName"] == "later_id" for column in compact[1][3])


def test_prompt_budget_protects_late_fresh_and_connector_rows(monkeypatch):
    """Fresh anchors/connectors survive a tight shell budget."""

    monkeypatch.setattr(Config, "SCHEMA_MAX_CONTEXT_CHARS", 80)
    monkeypatch.setattr(Config, "SCHEMA_MAX_COLUMNS_TOTAL", 20)
    rows = [
        ["old_one", "old description", "Foreign keys: []", []],
        ["old_two", "old description", "Foreign keys: []", []],
        ["fresh_anchor", "fresh description", "Foreign keys: []", []],
        ["bridge", "connector description", "Foreign keys: []", []],
    ]

    compact, truncated = _apply_prompt_budget(
        rows,
        {"bridge"},
        protected_table_names={"fresh_anchor"},
    )

    import json
    assert truncated is True
    assert len(json.dumps(compact, ensure_ascii=False, default=str)) <= 80
    names = {row[0] for row in compact}
    assert {"fresh_anchor", "bridge"}.issubset(names)
