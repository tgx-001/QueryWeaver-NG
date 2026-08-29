"""Contract tests for Retriever V2 evidence alignment and output budgets."""

from types import SimpleNamespace

import pytest

from api.retrieval import service

pytestmark = pytest.mark.unit


def test_aligned_hits_preserve_query_rank_distance_and_column_parent():
    hits = service._aligned_hits(  # pylint: disable=protected-access
        {
            "metadatas": [
                [
                    {"table_name": "orders", "name": "order_id"},
                    {"table_name": "customers", "name": "customer_id"},
                ],
                [{"table_name": "customers", "column_name": "name"}],
            ],
            "distances": [[0.0, 3.0], [1.0]],
        },
        route="column_parent",
    )

    assert [(item.table_name, item.source_id, item.rank) for item in hits] == [
        ("orders", "column_parent:0", 1),
        ("customers", "column_parent:0", 2),
        ("customers", "column_parent:1", 1),
    ]
    assert hits[0].similarity == 1.0
    assert hits[1].similarity == 0.25
    assert [item.column_name for item in hits] == [
        "order_id", "customer_id", "name",
    ]


@pytest.mark.asyncio
async def test_retriever_initial_does_not_query_neighbors(monkeypatch):
    neighbor_called = False

    async def vector(*_args, **_kwargs):
        from api.retrieval.models import RetrievalEvidence
        return [
            RetrievalEvidence(
                table_name="orders", route="table_vector",
                source_id="table_vector:0", rank=1, similarity=1.0,
            )
        ]

    async def paths(*_args, **_kwargs):
        return []

    async def neighbor(*_args, **_kwargs):
        nonlocal neighbor_called
        neighbor_called = True
        return []

    async def details(*_args, **_kwargs):
        return [["orders", "d", "Foreign keys: []", []]]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_neighbor_evidence", neighbor)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", ["orders"], [], include_neighbor=False,
    )

    assert [row[0] for row in result.tables] == ["orders"]
    assert result.neighbor_fallback_used is False
    assert neighbor_called is False


@pytest.mark.asyncio
async def test_retriever_uses_raw_query_as_distinct_evidence_route(monkeypatch):
    calls = []

    async def vector(
        _stores, _graph_id, table_descs, column_descs, *, replan, top_k,
        raw_query=False, retrieval_round=0,
    ):
        calls.append((list(table_descs), list(column_descs), raw_query, retrieval_round))
        if raw_query:
            from api.retrieval.models import RetrievalEvidence
            return [RetrievalEvidence(
                table_name="orders", route="raw_query",
                source_id="raw_query:0", rank=1, similarity=1.0,
            )]
        return []

    async def paths(*_args, **_kwargs):
        return []

    async def details(*_args, **_kwargs):
        return [["orders", "d", "Foreign keys: []", []]]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", [], [], raw_query="show orders",
    )

    assert calls == [([], [], False, 0), (["show orders"], [], True, 0)]
    assert result.ranked_tables[0].evidence[0].route == "raw_query"


@pytest.mark.asyncio
async def test_retriever_always_fuses_raw_query_with_partial_rewrite(monkeypatch):
    calls = []
    from api.retrieval.models import RetrievalEvidence

    async def vector(
        _stores, _graph_id, table_descs, column_descs, *, replan, top_k,
        raw_query=False, retrieval_round=0,
    ):
        del replan, top_k
        calls.append((list(table_descs), list(column_descs), raw_query, retrieval_round))
        if raw_query:
            return [
                RetrievalEvidence(
                    table_name="satscores", route="raw_query",
                    source_id="raw_query:0", rank=1, similarity=1.0,
                ),
                RetrievalEvidence(
                    table_name="schools", route="raw_query",
                    source_id="raw_query:0", rank=2, similarity=0.9,
                ),
            ]
        return [RetrievalEvidence(
            table_name="satscores", route="table_vector",
            source_id="table_vector:0", rank=1, similarity=1.0,
        )]

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        return [[name, name, "Foreign keys: []", []] for name in names]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", ["only satscores"], [], raw_query="schools and satscores",
    )

    assert any(call[2] is True for call in calls)
    assert any(call[2] is False for call in calls)
    assert {item.table_name for item in result.ranked_tables} >= {"satscores", "schools"}
    schools = next(item for item in result.ranked_tables if item.table_name == "schools")
    assert any(evidence.route == "raw_query" for evidence in schools.evidence)


@pytest.mark.asyncio
async def test_raw_query_retrieves_table_and_concrete_column_routes(monkeypatch):
    """The raw question must contribute independent table and column signals."""

    from api.retrieval.models import RetrievalEvidence

    calls = []

    async def vector(
        _stores, _graph_id, table_descs, column_descs, *, replan, top_k,
        raw_query=False, raw_query_columns=False, retrieval_round=0,
    ):
        del replan, top_k, retrieval_round
        calls.append((list(table_descs), list(column_descs), raw_query, raw_query_columns))
        if raw_query and raw_query_columns:
            return [RetrievalEvidence(
                table_name="orders", column_name="shipped_at",
                route="raw_query_column", source_id="raw_query_column:0",
                rank=1, similarity=0.9,
            )]
        if raw_query:
            return [RetrievalEvidence(
                table_name="orders", route="raw_query",
                source_id="raw_query:0", rank=1, similarity=1.0,
            )]
        return []

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        return [[name, "", "Foreign keys: []", [
            {"columnName": "id", "keyType": "PRIMARY KEY"},
            {"columnName": "shipped_at", "dataType": "datetime"},
        ]] for name in names]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", [], [], raw_query="orders shipped last month",
    )

    assert (['orders shipped last month'], ['orders shipped last month'], True, True) in calls
    table = result.ranked_tables[0]
    assert "shipped_at" in table.matched_columns
    assert result.protected_columns_by_table["orders"] == ("shipped_at",)
    metadata = result.safe_metadata()
    assert metadata["protected_column_refs"] == ["orders.shipped_at"]


@pytest.mark.asyncio
async def test_protected_columns_are_kept_per_table_in_result_and_metadata(monkeypatch):
    """Distinct column hits must never leak from one table to another."""

    from api.retrieval.models import RetrievalEvidence

    async def vector(
        _stores, _graph_id, _table_descs, _column_descs, *, replan, top_k,
        raw_query=False, raw_query_columns=False, retrieval_round=0,
    ):
        del replan, top_k, raw_query, raw_query_columns, retrieval_round
        return [
            RetrievalEvidence(
                table_name="orders", column_name="shipped_at",
                route="column_parent", source_id="column_parent:0",
                rank=1, similarity=1.0,
            ),
            RetrievalEvidence(
                table_name="customers", column_name="customer_name",
                route="column_parent", source_id="column_parent:1",
                rank=1, similarity=0.95,
            ),
        ]

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        columns = {
            "orders": [
                {"columnName": "id", "keyType": "PRIMARY KEY"},
                {"columnName": "shipped_at", "dataType": "datetime"},
            ],
            "customers": [
                {"columnName": "id", "keyType": "PRIMARY KEY"},
                {"columnName": "customer_name", "dataType": "varchar"},
            ],
        }
        return [
            [name, "", "Foreign keys: []", columns[name]]
            for name in names
        ]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", ["order shipment"], ["customer name"],
    )

    assert result.protected_columns_by_table == {
        "orders": ("shipped_at",),
        "customers": ("customer_name",),
    }
    metadata = result.safe_metadata()
    assert metadata["protected_columns_by_table"] == {
        "orders": ["shipped_at"],
        "customers": ["customer_name"],
    }
    assert set(metadata["protected_column_refs"]) == {
        "orders.shipped_at", "customers.customer_name",
    }
    assert "customer_name" not in metadata["protected_columns_by_table"]["orders"]
    assert "shipped_at" not in metadata["protected_columns_by_table"]["customers"]


@pytest.mark.asyncio
async def test_raw_query_lexically_protects_explicit_columns_only_on_selected_tables(monkeypatch):
    """Explicit wide-table columns survive when the vector index misses them."""

    from api.retrieval.models import RetrievalEvidence

    async def vector(
        _stores, _graph_id, _table_descs, _column_descs, *, replan, top_k,
        raw_query=False, raw_query_columns=False, retrieval_round=0,
    ):
        del replan, top_k, raw_query_columns, retrieval_round
        if not raw_query:
            return []
        # Deliberately return only table evidence: the lexical fallback must
        # recover the concrete columns from the selected table details.
        return [
            RetrievalEvidence(
                table_name="match", route="raw_query", source_id="raw_query:0",
                rank=1, similarity=1.0,
            ),
            RetrievalEvidence(
                table_name="league", route="raw_query", source_id="raw_query:0",
                rank=2, similarity=0.9,
            ),
        ]

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        rows = {
            "match": [
                {"columnName": "id", "keyType": "PRIMARY KEY"},
                {"columnName": "name", "dataType": "varchar"},
                {"columnName": "season", "dataType": "varchar"},
                {"columnName": "home_team_goal", "dataType": "integer"},
                {"columnName": "away_team_goal", "dataType": "integer"},
            ],
            "league": [
                {"columnName": "id", "keyType": "PRIMARY KEY"},
                {"columnName": "name", "dataType": "varchar"},
            ],
        }
        return [[name, "", "Foreign keys: []", rows[name]] for name in names]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", [], [],
        raw_query="2015/2016 season and league name with home and away goals",
    )

    assert result.protected_columns_by_table["match"] == ("season",)
    assert result.protected_columns_by_table["league"] == ("name",)
    metadata = result.safe_metadata()
    assert metadata["protected_columns_by_table"] == {
        "match": ["season"], "league": ["name"],
    }
    assert "match.season" in metadata["protected_column_refs"]
    assert "league.name" in metadata["protected_column_refs"]
    assert "name" not in result.protected_columns_by_table["match"]
    assert "id" not in result.protected_columns_by_table["match"]
    assert "id" not in result.protected_columns_by_table["league"]
    prompt_columns = {
        row[0]: {column["columnName"] for column in row[3]}
        for row in result.tables
    }
    assert "season" in prompt_columns["match"]
    assert "name" in prompt_columns["league"]


def test_prompt_budget_reports_matched_emitted_and_dropped_protected_columns(monkeypatch):
    monkeypatch.setattr(service.Config, "SCHEMA_MAX_CONTEXT_CHARS", 4_000)
    monkeypatch.setattr(service.Config, "SCHEMA_MAX_COLUMNS_TOTAL", 1)
    rows = [[
        "orders", "orders", "Foreign keys: []", [
            {"columnName": "id", "keyType": "PRIMARY KEY"},
            {"columnName": "shipped_at", "dataType": "datetime"},
            {"columnName": "status", "dataType": "varchar"},
        ],
    ]]

    compact, truncated, diagnostics = service._apply_prompt_budget(  # pylint: disable=protected-access
        rows, set(),
        protected_columns_by_table={"orders": ("shipped_at", "status")},
        return_diagnostics=True,
    )

    assert truncated is True
    assert diagnostics["matched_column_refs"] == [
        "orders.shipped_at", "orders.status",
    ]
    assert diagnostics["protected_column_refs"] == ["orders.shipped_at"]
    assert diagnostics["dropped_protected_column_refs"] == ["orders.status"]
    assert [column["columnName"] for column in compact[0][3]] == ["shipped_at"]


@pytest.mark.asyncio
async def test_raw_query_minimum_seeds_survive_relative_margin(monkeypatch):
    """A high first raw hit must not hide the second raw route seed."""

    from api.retrieval.models import RetrievalEvidence

    monkeypatch.setattr(service.Config, "SCHEMA_VECTOR_RELATIVE_MARGIN", 0.01)
    monkeypatch.setattr(service.Config, "SCHEMA_RAW_QUERY_MIN_SEEDS", 2)
    monkeypatch.setattr(service.Config, "SCHEMA_VECTOR_MIN_SEEDS", 1)
    monkeypatch.setattr(service.Config, "SCHEMA_VECTOR_MAX_SEEDS", 1)

    async def vector(
        _stores, _graph_id, _table_descs, _column_descs, *, raw_query=False,
        **_kwargs,
    ):
        if not raw_query:
            return []
        return [
            RetrievalEvidence(
                table_name="satscores", route="raw_query", source_id="raw_query:0",
                rank=1, similarity=1.0,
            ),
            RetrievalEvidence(
                table_name="schools", route="raw_query", source_id="raw_query:0",
                rank=2, similarity=0.8,
            ),
        ]

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        return [[name, "", "Foreign keys: []", []] for name in names]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", ["only satscores"], [], raw_query="schools and satscores",
    )

    assert {item.table_name for item in result.ranked_tables} >= {
        "satscores", "schools",
    }


@pytest.mark.asyncio
async def test_replan_passes_existing_tables_as_protected_budget(monkeypatch):
    from api.retrieval.models import RankedTable, RetrievalEvidence

    captured = {}

    async def vector(*_args, **_kwargs):
        return [RetrievalEvidence(
            table_name="new_anchor", route="replan_table",
            source_id="replan_table:0", rank=1, similarity=1.0,
        )]

    async def paths(*_args, **_kwargs):
        return []

    async def details(_stores, _graph_id, names):
        return [[name, "", "Foreign keys: []", []] for name in names]

    def select(*args, **kwargs):
        del args
        captured.update(kwargs)
        return [
            RankedTable(table_name="existing", score=1.0),
            RankedTable(
                table_name="new_anchor", score=0.9, newly_discovered=True,
            ),
        ], [], False

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_table_details", details)
    monkeypatch.setattr(service, "select_topology_aware", select)

    result = await service.retrieve_schema_v2(
        "g", ["new anchor"], [], existing_tables=[
            ["existing", "", "Foreign keys: []", []],
        ], replan=True,
    )

    assert captured["protected_table_names"] == ["existing"]
    assert captured["min_new_anchors"] == 1
    assert result.selected_counts["new_anchor"] == 1


@pytest.mark.asyncio
async def test_neighbor_fallback_records_attempt_even_when_empty(monkeypatch):
    from api.retrieval.models import RetrievalEvidence

    async def vector(*_args, **_kwargs):
        return [RetrievalEvidence(
            table_name="orders", route="table_vector",
            source_id="table_vector:0", rank=1, similarity=1.0,
        )]

    async def paths(*_args, **_kwargs):
        return []

    async def neighbor(*_args, **_kwargs):
        return []

    async def details(*_args, **_kwargs):
        return [["orders", "d", "Foreign keys: []", []]]

    monkeypatch.setattr(service, "resolve_stores", lambda _db: SimpleNamespace())
    monkeypatch.setattr(service, "_vector_evidence", vector)
    monkeypatch.setattr(service, "_connector_paths", paths)
    monkeypatch.setattr(service, "_neighbor_evidence", neighbor)
    monkeypatch.setattr(service, "_table_details", details)

    result = await service.retrieve_schema_v2(
        "g", ["orders"], [], include_neighbor=True,
    )

    assert result.neighbor_fallback_attempted is True
    assert result.neighbor_fallback_used is False
