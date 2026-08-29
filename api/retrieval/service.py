"""Evidence-preserving Schema Retriever V2 service.

This module depends only on storage/config and pure retrieval contracts.  It
must not import Pipeline V2 or agents, which keeps the compatibility facade in
``api.graph`` free of circular dependencies.
"""
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from itertools import combinations
from typing import Any, Iterable, Mapping, Optional

from api.config import Config
from api.core.db_resolver import resolve_stores
from api.observability import current_execution_context
from api.observability.provider import safe_record_event, safe_record_metric

from .budget import select_topology_aware
from .fusion import gate_hits, weighted_rrf
from .models import ConnectorPath, RankedSchemaResult, RetrievalEvidence

log = logging.getLogger(__name__)


def _record_trace(summary: dict[str, Any]) -> None:
    """Publish bounded retrieval diagnostics when a request context exists."""

    try:
        context = current_execution_context.get()
    except LookupError:  # pragma: no cover - no request context installed
        context = None
    if context is None:
        return
    safe_record_event(context, "schema_retrieval", summary)
    candidate_counts = summary.get("candidate_counts", {})
    selected_counts = summary.get("selected_counts", {})
    for route, value in candidate_counts.items():
        safe_record_metric(context, f"schema_candidates_{route}", value)
    for role, value in selected_counts.items():
        safe_record_metric(context, f"schema_selected_{role}", value)


def _similarity(distance: Any) -> Optional[float]:
    """Map non-negative L2 distance to a bounded monotonic similarity."""

    try:
        value = float(distance)
    except (TypeError, ValueError):
        return None
    if value < 0 or not math.isfinite(value):
        return None
    return 1.0 / (1.0 + value)


def _aligned_hits(
    result: Any,
    *,
    route: str,
    retrieval_round: int = 0,
) -> list[RetrievalEvidence]:
    """Preserve Chroma query index, rank, distance and route evidence."""

    if not isinstance(result, dict):
        return []
    metadatas = result.get("metadatas") or []
    distances = result.get("distances") or []
    hits: list[RetrievalEvidence] = []
    for query_index, meta_batch in enumerate(metadatas):
        distance_batch = distances[query_index] if query_index < len(distances) else []
        for rank_index, metadata in enumerate(meta_batch or []):
            if not isinstance(metadata, dict):
                continue
            is_table_route = route in {
                "table_vector", "replan_table", "raw_query", "existing",
                "connector", "neighbor",
            }
            name = metadata.get("name") if is_table_route else metadata.get("table_name")
            column_name = None
            if not is_table_route:
                # Column indexes have used both ``name`` and
                # ``column_name`` over time.  The parent table is always
                # carried in ``table_name``; retain the concrete hit so
                # prompt budgeting can protect it later.
                column_name = (
                    metadata.get("column_name")
                    or metadata.get("columnName")
                    or metadata.get("name")
                )
            if not name:
                continue
            distance = distance_batch[rank_index] if rank_index < len(distance_batch) else None
            hits.append(RetrievalEvidence(
                table_name=str(name),
                column_name=(str(column_name) if column_name else None),
                route=route,
                source_id=f"{route}:{query_index}",
                rank=rank_index + 1,
                distance=float(distance) if isinstance(distance, (int, float)) else None,
                similarity=_similarity(distance),
                query_index=query_index,
                retrieval_round=retrieval_round,
            ))
    return hits


async def _vector_evidence(
    stores: Any,
    graph_id: str,
    table_descriptions: list[str],
    column_descriptions: list[str],
    *,
    replan: bool,
    top_k: int,
    raw_query: bool = False,
    raw_query_columns: bool = False,
    retrieval_round: int = 0,
) -> list[RetrievalEvidence]:
    all_descriptions = table_descriptions + column_descriptions
    if not all_descriptions:
        return []
    try:
        embeddings = await asyncio.to_thread(Config.EMBEDDING_MODEL.embed, all_descriptions)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Schema V2 embedding failed (%s)", type(exc).__name__)
        return []
    table_embeddings = embeddings[:len(table_descriptions)]
    column_embeddings = embeddings[len(table_descriptions):]
    table_route = "raw_query" if raw_query else (
        "replan_table" if replan else "table_vector"
    )
    column_route = (
        "raw_query_column" if raw_query_columns else
        ("replan_column" if replan else "column_parent")
    )

    async def query(collection: str, values: list[Any]) -> dict[str, Any]:
        if not values:
            return {}
        try:
            return await stores.chroma.query(
                collection,
                query_embeddings=values,
                n_results=top_k,
                where={"graph_id": graph_id},
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Schema V2 vector query failed (%s)", type(exc).__name__)
            return {}

    table_result, column_result = await asyncio.gather(
        query(Config.CHROMA_TABLES_COLLECTION, table_embeddings),
        query(Config.CHROMA_COLUMNS_COLLECTION, column_embeddings),
    )
    return _aligned_hits(
        table_result, route=table_route, retrieval_round=retrieval_round,
    ) + _aligned_hits(
        column_result, route=column_route, retrieval_round=retrieval_round,
    )


async def _connector_paths(
    stores: Any, graph_id: str, anchor_names: list[str], max_hops: int,
) -> list[ConnectorPath]:
    pairs = [list(pair) for pair in combinations(anchor_names, 2)]
    if not pairs:
        return []
    # Cypher does not accept a parameter in a variable-length pattern.  Keep
    # the interpolated value strictly numeric and bounded before constructing
    # the query; the WHERE clause below still enforces the configured limit.
    try:
        hop_limit = min(12, max(1, int(max_hops)))
    except (TypeError, ValueError):
        hop_limit = 3
    query = f"""
            UNWIND $pairs AS pair
            MATCH (a:Table {{graph_id: $graph_id, name: pair[0]}})
            MATCH (b:Table {{graph_id: $graph_id, name: pair[1]}})
            MATCH p = allShortestPaths((a)-[*..{hop_limit}]-(b))
            WITH pair, [n IN nodes(p) WHERE 'Table' IN labels(n) | n.name] AS table_path
            WITH pair, table_path, size(table_path) - 1 AS edge_count
            WHERE edge_count >= 1 AND edge_count <= $max_hops
            RETURN pair[0] AS source_anchor, pair[1] AS target_anchor,
                   table_path, edge_count
            ORDER BY source_anchor, target_anchor, edge_count, table_path
            """
    try:
        records = await stores.neo4j.run(
            query,
            graph_id=graph_id,
            pairs=pairs,
            max_hops=max_hops,
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Schema V2 connector query failed (%s)", type(exc).__name__)
        return []
    paths: list[ConnectorPath] = []
    for record in records:
        table_path = tuple(str(item) for item in (record.get("table_path") or []) if item)
        if len(table_path) < 2:
            continue
        paths.append(ConnectorPath(
            source_anchor=str(record.get("source_anchor")),
            target_anchor=str(record.get("target_anchor")),
            table_path=table_path,
            edge_count=int(record.get("edge_count") or len(table_path) - 1),
            confidence=float(record.get("confidence") or 1.0),
            path_score=float(record.get("path_score") or 0.0),
        ))
    return paths


async def _neighbor_evidence(
    stores: Any, graph_id: str, seeds: list[str], maximum: int,
) -> list[RetrievalEvidence]:
    if not seeds or maximum <= 0:
        return []
    try:
        records = await stores.neo4j.run(
            """
            UNWIND range(0, size($seeds) - 1) AS seed_rank
            MATCH (seed:Table {graph_id: $graph_id, name: $seeds[seed_rank]})
            MATCH (seed)-[:BELONGS_TO]-(:Column)-[:REFERENCES]-(:Column)
                  -[:BELONGS_TO]-(neighbor:Table {graph_id: $graph_id})
            WHERE neighbor.name <> seed.name
            OPTIONAL MATCH (neighbor)-[:BELONGS_TO]-(:Column)-[:REFERENCES]-(:Column)
                           -[:BELONGS_TO]-(degree_neighbor:Table {graph_id: $graph_id})
            RETURN seed.name AS seed, seed_rank + 1 AS seed_rank,
                   neighbor.name AS neighbor, count(DISTINCT degree_neighbor) AS degree
            ORDER BY seed_rank ASC, degree ASC, neighbor ASC
            LIMIT $limit
            """,
            graph_id=graph_id,
            seeds=seeds,
            limit=max(maximum * max(1, len(seeds)) * 4, maximum),
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Schema V2 neighbor query failed (%s)", type(exc).__name__)
        return []
    scores: dict[str, float] = {}
    best_seed: dict[str, tuple[float, str]] = {}
    for record in records:
        name = str(record.get("neighbor") or "")
        if not name:
            continue
        seed_rank = max(1, int(record.get("seed_rank") or 1))
        degree = max(0, int(record.get("degree") or 0))
        contribution = 1.0 / (10 + seed_rank) / math.log(2 + degree)
        scores[name] = scores.get(name, 0.0) + contribution
        seed = str(record.get("seed") or "")
        if seed and (
            name not in best_seed or contribution > best_seed[name][0]
        ):
            best_seed[name] = (contribution, seed)
    ordered = sorted(scores, key=lambda name: (-scores[name], name.lower()))[:maximum]
    return [
        RetrievalEvidence(
            table_name=name,
            route="neighbor",
            source_id=f"neighbor:{best_seed.get(name, (0.0, 'unknown'))[1]}",
            rank=index + 1,
            similarity=min(1.0, scores[name]),
            seed_table=best_seed.get(name, (0.0, None))[1],
        )
        for index, name in enumerate(ordered)
    ]


async def _table_details(stores: Any, graph_id: str, names: list[str]) -> list[list[Any]]:
    if not names:
        return []
    records = await stores.neo4j.run(
        """
        MATCH (t:Table {graph_id: $graph_id})
        WHERE t.name IN $names
        OPTIONAL MATCH (c:Column {graph_id: $graph_id})-[:BELONGS_TO]->(t)
        RETURN t.name AS name, t.description AS description,
               t.foreign_keys AS foreign_keys,
               collect({columnName: c.name, description: c.description,
                        dataType: c.type, keyType: c.key_type,
                        nullable: c.nullable}) AS columns
        """,
        graph_id=graph_id,
        names=names,
    )
    by_name = {}
    for record in records:
        columns = [
            column for column in (record.get("columns") or [])
            if isinstance(column, dict) and column.get("columnName")
        ]
        foreign_keys = record.get("foreign_keys") or "[]"
        if not isinstance(foreign_keys, str) or not foreign_keys.startswith("Foreign keys: "):
            foreign_keys = "Foreign keys: " + str(foreign_keys)
        by_name[str(record.get("name"))] = [
            record.get("name"), record.get("description"), foreign_keys, columns,
        ]
    return [by_name[name] for name in names if name in by_name]


_KEY_COLUMN_TYPES = frozenset({
    "PRIMARY KEY", "FOREIGN KEY", "UNIQUE KEY", "PRIMARY", "FOREIGN", "UNIQUE",
})


def _schema_context_chars(rows: list[list[Any]]) -> int:
    """Measure the same JSON representation that is sent to the analyzer."""

    return len(json.dumps(rows, ensure_ascii=False, default=str))


def _schema_text(value: Any, limit: int) -> str:
    """Return bounded schema text without allowing a single field to dominate."""

    return str(value or "")[:max(0, limit)]


def _is_key_column(column: Any) -> bool:
    if not isinstance(column, dict):
        return False
    key_type = str(column.get("keyType") or "").strip().upper()
    return key_type in _KEY_COLUMN_TYPES or any(
        marker in key_type for marker in ("PRIMARY KEY", "FOREIGN KEY", "UNIQUE KEY")
    )


def _ordered_columns(
    row: list[Any],
    connector_names: set[str],
    protected_columns: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Normalize columns and put protected/key columns ahead of ordinary ones."""

    values = [
        column for column in (row[3] if len(row) > 3 else []) or ()
        if isinstance(column, dict) and column.get("columnName")
    ]
    connector_lookup = {str(name).casefold() for name in connector_names if name}
    if row and str(row[0]).casefold() in connector_lookup:
        values = [column for column in values if _is_key_column(column)]
    protected_lookup = {
        str(name).casefold() for name in (protected_columns or ()) if name
    }
    return sorted(
        values,
        key=lambda column: (
            0 if str(column.get("columnName")).casefold() in protected_lookup
            else 1 if _is_key_column(column) else 2,
            str(column.get("columnName")).lower(),
        ),
    )


def _compact_column(column: dict[str, Any], *, include_description: bool = True) -> dict[str, Any]:
    """Create a bounded column object suitable for a prompt budget trial."""

    result: dict[str, Any] = {
        "columnName": _schema_text(column.get("columnName"), 256),
    }
    for key, limit in (("description", 256), ("dataType", 96), ("keyType", 64)):
        if key == "description" and not include_description:
            continue
        value = column.get(key)
        if value not in (None, ""):
            result[key] = _schema_text(value, limit)
    if column.get("nullable") is not None:
        result["nullable"] = bool(column.get("nullable"))
    return result


def _copy_schema_rows(rows: list[list[Any]]) -> list[list[Any]]:
    return [
        [row[0], row[1], row[2], list(row[3] or [])]
        for row in rows
    ]


def _try_add_column(
    output: list[list[Any]], index: int, column: dict[str, Any], limit: int,
) -> bool:
    """Append one column only when the complete serialized context still fits."""

    variants = (
        _compact_column(column),
        _compact_column(column, include_description=False),
        {"columnName": _schema_text(column.get("columnName"), 256)},
    )
    for candidate in variants:
        trial = _copy_schema_rows(output)
        trial[index][3].append(candidate)
        if _schema_context_chars(trial) <= limit:
            output[index][3].append(candidate)
            return True
    return False


def _try_add_text(
    output: list[list[Any]], index: int, field: int, value: Any,
    limit: int, maximum: int,
) -> tuple[bool, bool]:
    """Add a bounded description/FK string, shrinking it to remaining space."""

    text = _schema_text(value, maximum)
    if not text:
        return False, bool(value)
    trial = _copy_schema_rows(output)
    trial[index][field] = text
    if _schema_context_chars(trial) <= limit:
        output[index][field] = text
        return True, len(text) < len(str(value or ""))
    low, high = 0, len(text)
    best = ""
    while low <= high:
        middle = (low + high) // 2
        trial = _copy_schema_rows(output)
        trial[index][field] = text[:middle]
        if _schema_context_chars(trial) <= limit:
            best = text[:middle]
            low = middle + 1
        else:
            high = middle - 1
    if best:
        output[index][field] = best
        return True, True
    return False, True


def _apply_prompt_budget(
    rows: list[list[Any]],
    connector_names: set[str],
    protected_table_names: Iterable[str] = (),
    protected_columns_by_table: Optional[Mapping[str, Iterable[str]]] = None,
    *,
    return_diagnostics: bool = False,
) -> tuple[list[list[Any]], bool] | tuple[list[list[Any]], bool, dict[str, Any]]:
    """Apply a strict character/column budget while preserving schema recall.

    The previous implementation only removed tables after the first row had
    already consumed the whole JSON budget.  This implementation first fits
    compact shells for as many tables as possible, then adds table details and
    columns round-robin.  Consequently a wide first table cannot starve later
    anchors, while key columns and connector metadata are considered first.
    ``protected_table_names`` is an optional per-retrieval priority set.  It
    is used for fresh anchors/Neighbor rows during replanning; connector names
    are always protected as well.  Protection affects only which rows are
    dropped under pressure and never relaxes the hard character/column bound.
    """

    limit = max(0, int(Config.SCHEMA_MAX_CONTEXT_CHARS))
    max_columns = max(0, int(Config.SCHEMA_MAX_COLUMNS_TOTAL))
    if limit <= 0:
        if not return_diagnostics:
            return [], bool(rows)
        matched_refs: list[str] = []
        for table, columns in (protected_columns_by_table or {}).items():
            values = [columns] if isinstance(columns, str) else columns or ()
            for column in values:
                matched_refs.append(f"{table}.{column}")
        diagnostics = {
            "matched_column_refs": matched_refs[:128],
            "protected_column_refs": [],
            "dropped_protected_column_refs": matched_refs[:128],
            "matched_column_count": len(matched_refs),
            "protected_column_count": 0,
            "dropped_protected_column_count": len(matched_refs),
        }
        return [], bool(rows), diagnostics

    connector_lookup = {
        str(name).casefold() for name in (connector_names or ()) if name
    }
    protected_lookup = set(connector_lookup)
    protected_lookup.update(
        str(name).casefold()
        for name in (protected_table_names or ())
        if name
    )

    protected_columns_by_table = protected_columns_by_table or {}
    protected_columns_lookup = {
        str(table).casefold(): {
            str(column).casefold()
            for column in ([columns] if isinstance(columns, str) else columns)
            if column
        }
        for table, columns in protected_columns_by_table.items()
        if table
    }
    normalized: list[tuple[list[Any], str, str, list[dict[str, Any]]]] = []
    for raw_row in rows:
        if not isinstance(raw_row, (list, tuple)) or not raw_row:
            continue
        row = list(raw_row)
        name = _schema_text(row[0], 256)
        if not name:
            continue
        normalized.append((
            [
                name,
                # Start with a compact shell.  Original descriptions/FKs are
                # kept in the tuple below and allocated in a fair second
                # pass; otherwise the first wide row defeats this budget.
                "",
                "",
                [],
            ],
            _schema_text(row[1] if len(row) > 1 else "", 120_000),
            _schema_text(row[2] if len(row) > 2 else "", 120_000),
            _ordered_columns(
                row,
                connector_names,
                protected_columns_lookup.get(name.casefold(), ()),
            ),
        ))

    original_order = {
        shell[0]: index for index, (shell, _description, _foreign_keys, _columns)
        in enumerate(normalized)
    }
    # Reserve shells for fresh/connector rows first.  We restore input order
    # before returning so ranking order remains stable to downstream callers.
    normalized.sort(key=lambda item: (
        item[0][0].casefold() not in protected_lookup,
        original_order.get(item[0][0], len(original_order)),
    ))

    output: list[list[Any]] = []
    truncated = len(normalized) != len(rows)
    # Reserve compact shells for every table before adding any wide content.
    # If an unusually small configured budget cannot hold all shells, retain
    # the highest-priority prefix and let the final safety pass trim safely.
    for shell, _description, _foreign_keys, _columns in normalized:
        trial = _copy_schema_rows(output + [shell])
        if _schema_context_chars(trial) <= limit or not output:
            if _schema_context_chars(trial) <= limit:
                output.append(shell)
            else:
                # Even the table name may be too long for a pathological test
                # budget.  Keep a shortened shell only when it can fit.
                available = max(1, limit - _schema_context_chars(["", "", "", []]))
                shell[0] = shell[0][:available]
                trial = _copy_schema_rows(output + [shell])
                if _schema_context_chars(trial) <= limit:
                    output.append(shell)
                else:
                    truncated = True
                    break
        else:
            # A non-fitting low-priority shell must not prevent a later
            # protected anchor/connector from being considered.
            truncated = True
            continue
    if len(output) < len(normalized):
        truncated = True

    source_by_name = {
        shell[0]: (shell, description, foreign_keys, columns)
        for shell, description, foreign_keys, columns in normalized
    }
    # Keep an immutable view of the fetched columns for diagnostics.  The
    # allocation passes below consume each queue with ``pop(0)``; deriving
    # ``matched_column_refs`` after those passes would therefore incorrectly
    # report an empty set even when protected columns were emitted.
    source_columns_by_table = {
        shell[0].casefold(): {
            str(column.get("columnName")).casefold(): str(column.get("columnName"))
            for column in columns
            if isinstance(column, dict) and column.get("columnName")
        }
        for shell, _description, _foreign_keys, columns in normalized
    }
    queues = [source_by_name[row[0]][3] for row in output]
    column_count = 0
    # First reserve concrete columns that the vector index matched.  This is
    # intentionally separate from the key pass below: a semantic column hit
    # is useful evidence even when it is not a PK/FK, and must not be crowded
    # out by ordinary columns from an earlier wide table.
    while column_count < max_columns and any(queues):
        progressed = False
        for index, queue in enumerate(queues):
            if not queue or column_count >= max_columns:
                continue
            if not (
                str(queue[0].get("columnName", "")).casefold()
                in protected_columns_lookup.get(output[index][0].casefold(), set())
            ):
                continue
            column = queue.pop(0)
            if _try_add_column(output, index, column, limit):
                column_count += 1
                progressed = True
            else:
                truncated = True
        if not progressed:
            break
    # Reserve key columns for every table before allocating prose.  This is
    # important for a small budget: a wide first table may have a very long
    # description, but a later table's primary/foreign key is more useful for
    # joins and must not be crowded out.
    while column_count < max_columns and any(
        queue and _is_key_column(queue[0]) for queue in queues
    ):
        progressed = False
        for index, queue in enumerate(queues):
            if not queue or column_count >= max_columns or not _is_key_column(queue[0]):
                continue
            column = queue.pop(0)
            if _try_add_column(output, index, column, limit):
                column_count += 1
                progressed = True
            else:
                truncated = True
        if not progressed:
            break

    # Details are allocated once per table before ordinary columns, so
    # descriptions and foreign-key hints remain visible even when one table
    # has many non-key columns (key columns were reserved above).
    for index, row in enumerate(output):
        source = source_by_name.get(row[0], (row, "", "", []))
        _, description, foreign_keys, _columns = source
        _added, shortened = _try_add_text(output, index, 1, description, limit, 512)
        truncated = truncated or shortened
        _added, shortened = _try_add_text(output, index, 2, foreign_keys, limit, 768)
        truncated = truncated or shortened

    # Round-robin insertion prevents the first wide table from consuming all
    # remaining characters.  Key columns were handled in the reserved pass.
    while column_count < max_columns and any(queues):
        progressed = False
        for index, queue in enumerate(queues):
            if not queue or column_count >= max_columns:
                continue
            column = queue.pop(0)
            if _try_add_column(output, index, column, limit):
                column_count += 1
                progressed = True
            else:
                truncated = True
        if not progressed:
            if any(queues):
                truncated = True
            break
    if any(queues):
        truncated = True

    # Defensive final bound.  Normal additions already use complete-context
    # trials; this handles future changes to the row shape without allowing an
    # oversized prompt to escape the retrieval boundary.
    while output and _schema_context_chars(output) > limit:
        removable_column = next(
            (
                index for index in range(len(output) - 1, -1, -1)
                if output[index][3]
                and output[index][0].casefold() not in protected_lookup
            ),
            None,
        )
        if removable_column is None:
            removable_column = next(
                (
                    index for index in range(len(output) - 1, -1, -1)
                    if output[index][3]
                ),
                None,
            )
        if removable_column is not None:
            output[removable_column][3].pop()
            truncated = True
            continue
        removable_row = next(
            (
                index for index in range(len(output) - 1, -1, -1)
                if output[index][0].casefold() not in protected_lookup
            ),
            len(output) - 1,
        )
        output.pop(removable_row)
        truncated = True
    output.sort(key=lambda row: original_order.get(row[0], len(original_order)))
    if not return_diagnostics:
        return output, truncated

    # ``matched`` means a concrete column returned by column-vector
    # retrieval and present in the fetched table details.  Keep all refs in a
    # bounded, deterministic order; only these refs are considered protected
    # candidates for prompt allocation.
    emitted_columns_by_table = {
        str(row[0]).casefold(): {
            str(column.get("columnName")).casefold()
            for column in (row[3] or [])
            if isinstance(column, dict) and column.get("columnName")
        }
        for row in output
    }
    matched_refs: list[str] = []
    protected_refs: list[str] = []
    dropped_refs: list[str] = []
    for table_name, column_names in protected_columns_by_table.items():
        table_key = str(table_name).casefold()
        available = source_columns_by_table.get(table_key, {})
        emitted = emitted_columns_by_table.get(table_key, set())
        # Prefer the canonical spelling from table details over model/index
        # text, while retaining deterministic input order for ties.
        seen: set[str] = set()
        requested_values = (
            [column_names] if isinstance(column_names, str) else column_names or ()
        )
        for requested in requested_values:
            key = str(requested).casefold()
            canonical = available.get(key)
            if not canonical or key in seen:
                continue
            seen.add(key)
            ref = f"{table_name}.{canonical}"
            matched_refs.append(ref)
            if key in emitted:
                protected_refs.append(ref)
            else:
                dropped_refs.append(ref)
    diagnostics = {
        "matched_column_refs": matched_refs[:128],
        "protected_column_refs": protected_refs[:128],
        "dropped_protected_column_refs": dropped_refs[:128],
        "matched_column_count": len(matched_refs),
        "protected_column_count": len(protected_refs),
        "dropped_protected_column_count": len(dropped_refs),
    }
    return output, truncated, diagnostics


def _fingerprint(rows: Iterable[list[Any]]) -> str:
    shape = [
        [row[0], [str(column.get("columnName") or "") for column in (row[3] or [])]]
        for row in rows
    ]
    payload = json.dumps(shape, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_LEXICAL_GENERIC_COLUMNS = frozenset({"id", "name"})
_LEXICAL_GAP_WORDS = frozenset({"a", "an", "by", "for", "from", "of", "s", "the", "to"})


def _identifier_tokens(value: Any) -> tuple[str, ...]:
    """Normalize an identifier or free text into case-insensitive word tokens.

    Schema identifiers in the graph commonly use snake_case, while model
    questions may use natural language or camelCase.  Tokenizing both forms
    gives the lexical fallback a conservative exact-word match without
    treating a substring such as ``name`` in ``username`` as a hit.
    """

    text = str(value or "")
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    return tuple(token.casefold() for token in re.findall(r"[A-Za-z0-9]+", text))


def _contains_token_phrase(tokens: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    """Return whether ``phrase`` occurs as complete tokens in ``tokens``."""

    if not phrase or len(phrase) > len(tokens):
        return False
    width = len(phrase)
    return any(tokens[index:index + width] == phrase
               for index in range(len(tokens) - width + 1))


def _contains_related_tokens(
    tokens: tuple[str, ...],
    left: tuple[str, ...],
    right: tuple[str, ...],
) -> bool:
    """Match a table/column phrase with a small natural-language gap.

    This is used only for generic one-word columns (currently ``id`` and
    ``name``), for which matching the column alone would protect that column
    on every selected table.  Requiring the table phrase next to it prevents
    broad words in unrelated descriptions from becoming global protection.
    """

    if not left or not right:
        return False
    for first, second in ((left, right), (right, left)):
        first_width = len(first)
        second_width = len(second)
        for index in range(len(tokens) - first_width + 1):
            if tokens[index:index + first_width] != first:
                continue
            gap_start = index + first_width
            for gap in range(0, 3):
                second_start = gap_start + gap
                second_end = second_start + second_width
                if second_end > len(tokens):
                    break
                if (
                    tokens[gap_start:second_start]
                    and any(word not in _LEXICAL_GAP_WORDS
                            for word in tokens[gap_start:second_start])
                ):
                    continue
                if tokens[second_start:second_end] == second:
                    return True
    return False


def _lexical_column_protection(
    rows: Iterable[list[Any]],
    *,
    raw_query: Optional[str],
    table_descriptions: Iterable[str],
    column_descriptions: Iterable[str],
) -> dict[str, tuple[str, ...]]:
    """Find explicit column mentions within already selected table details.

    This fallback deliberately does not query an index or alter table scores.
    It only inspects the table rows selected by vector/RRF/topology retrieval,
    then returns canonical column names to feed the existing prompt budget.
    Generic columns such as ``id`` and ``name`` require a nearby table phrase;
    specific identifiers (for example ``season`` or ``league_id``) can match
    directly as complete normalized phrases.
    """

    documents: list[tuple[str, ...]] = []
    if raw_query and str(raw_query).strip():
        documents.append(_identifier_tokens(raw_query))
    documents.extend(
        tokens for tokens in (
            _identifier_tokens(value)
            for value in (*table_descriptions, *column_descriptions)
        ) if tokens
    )
    if not documents:
        return {}

    protected: dict[str, tuple[str, ...]] = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or not row or not row[0]:
            continue
        table_name = str(row[0])
        table_tokens = _identifier_tokens(table_name)
        if not table_tokens:
            continue
        columns = row[3] if len(row) > 3 else ()
        matches: list[str] = []
        for column in columns or ():
            if not isinstance(column, dict) or not column.get("columnName"):
                continue
            column_name = str(column["columnName"])
            column_tokens = _identifier_tokens(column_name)
            if not column_tokens:
                continue
            is_generic = (
                len(column_tokens) == 1
                and column_tokens[0] in _LEXICAL_GENERIC_COLUMNS
            )
            matched = any(
                _contains_related_tokens(tokens, table_tokens, column_tokens)
                if is_generic else _contains_token_phrase(tokens, column_tokens)
                for tokens in documents
            )
            if matched and column_name.casefold() not in {
                value.casefold() for value in matches
            }:
                matches.append(column_name)
        if matches:
            protected[table_name] = tuple(matches)
    return protected


async def retrieve_schema_v2(
    graph_id: str,
    table_descriptions: list[str],
    column_descriptions: list[str],
    *,
    db: Any = None,
    existing_tables: Optional[list[list[Any]]] = None,
    replan: bool = False,
    include_neighbor: bool = False,
    raw_query: Optional[str] = None,
    candidate_k: Optional[int] = None,
) -> RankedSchemaResult:
    """Retrieve, fuse and topology-budget schema candidates."""

    started = time.perf_counter()
    stores = resolve_stores(db)
    vector_k = max(1, int(candidate_k or Config.SCHEMA_VECTOR_CANDIDATE_K))
    # The original question is an independent evidence route, not merely a
    # zero-hit fallback.  A partial LLM rewrite can omit a bridge/anchor table
    # that the raw query retrieves, so both routes must contribute to RRF.
    # They use independent embeddings and can run concurrently without
    # changing connector/topology/budget semantics below.
    rewrite_task = _vector_evidence(
        stores,
        graph_id,
        table_descriptions,
        column_descriptions,
        replan=replan,
        top_k=vector_k,
        retrieval_round=1 if replan else 0,
    )
    raw_task = None
    if raw_query and not replan and str(raw_query).strip():
        async def _raw_query_evidence() -> list[RetrievalEvidence]:
            query = str(raw_query).strip()
            try:
                # Query the column index with the original question as an
                # independent signal too.  The parent table is derived from
                # each hit's metadata and the concrete matching column is
                # preserved.
                return await _vector_evidence(
                    stores, graph_id, [query], [query], replan=False,
                    top_k=vector_k, raw_query=True, raw_query_columns=True,
                    retrieval_round=0,
                )
            except TypeError as exc:
                # Compatibility for injected legacy test/facade retrievers
                # that predate the raw column route.  Real V2 service code
                # takes the branch above; the fallback cannot lose existing
                # table recall when an old callable is supplied.
                if "raw_query_columns" not in str(exc):
                    raise
                return await _vector_evidence(
                    stores, graph_id, [query], [], replan=False,
                    top_k=vector_k, raw_query=True, retrieval_round=0,
                )
        raw_task = _raw_query_evidence()
    if raw_task is None:
        evidence = await rewrite_task
    else:
        rewrite_evidence, raw_evidence = await asyncio.gather(
            rewrite_task, raw_task,
        )
        evidence = list(rewrite_evidence or ()) + list(raw_evidence or ())
    grouped: dict[str, list[RetrievalEvidence]] = {}
    for item in evidence:
        grouped.setdefault(item.source_id, []).append(item)
    gated: list[RetrievalEvidence] = []
    for source_hits in grouped.values():
        route = source_hits[0].route
        threshold = (
            Config.SCHEMA_COLUMN_MIN_SIMILARITY
            if route in ("column_parent", "replan_column", "raw_query_column")
            else Config.SCHEMA_TABLE_MIN_SIMILARITY
        )
        minimum_seeds = Config.SCHEMA_VECTOR_MIN_SEEDS
        maximum_seeds = Config.SCHEMA_VECTOR_MAX_SEEDS
        if route == "raw_query":
            # Raw question evidence is deliberately independent from the
            # rewrite route.  Preserve its leading recall floor even when a
            # relative-margin gate would otherwise keep only one seed; final
            # RRF/topology/table/character budgets still cap the result.
            minimum_seeds = max(
                minimum_seeds,
                int(getattr(Config, "SCHEMA_RAW_QUERY_MIN_SEEDS", 2)),
            )
            maximum_seeds = max(maximum_seeds, minimum_seeds)
        gated.extend(gate_hits(
            source_hits,
            minimum_similarity=threshold,
            minimum_seeds=minimum_seeds,
            maximum_seeds=maximum_seeds,
            relative_margin=Config.SCHEMA_VECTOR_RELATIVE_MARGIN,
        ))
    for index, row in enumerate(existing_tables or []):
        if row:
            gated.append(RetrievalEvidence(
                table_name=str(row[0]), route="existing", source_id="existing",
                rank=index + 1,
            ))
    weights = {
        "table_vector": Config.SCHEMA_TABLE_VECTOR_WEIGHT,
        "column_parent": Config.SCHEMA_COLUMN_VECTOR_WEIGHT,
        "raw_query": Config.SCHEMA_RAW_QUERY_WEIGHT,
        "raw_query_column": Config.SCHEMA_COLUMN_VECTOR_WEIGHT,
        "replan_table": Config.SCHEMA_REPLAN_TABLE_WEIGHT,
        "replan_column": Config.SCHEMA_REPLAN_COLUMN_WEIGHT,
        "existing": Config.SCHEMA_RAW_QUERY_WEIGHT,
        "neighbor": Config.SCHEMA_NEIGHBOR_WEIGHT,
    }
    ranked = weighted_rrf(gated, weights=weights, rrf_k=Config.SCHEMA_RRF_K)
    neighbor_attempted = False
    neighbor_hits: list[RetrievalEvidence] = []
    if include_neighbor and Config.SCHEMA_NEIGHBOR_FALLBACK_ENABLED:
        neighbor_attempted = True
        neighbor_hits = await _neighbor_evidence(
            stores,
            graph_id,
            [item.table_name for item in ranked[:Config.SCHEMA_NEIGHBOR_MAX_SEEDS]],
            Config.SCHEMA_NEIGHBOR_MAX_TABLES,
        )
        gated.extend(neighbor_hits)
        ranked = weighted_rrf(gated, weights=weights, rrf_k=Config.SCHEMA_RRF_K)
    existing_name_lookup = {
        str(row[0]).casefold()
        for row in (existing_tables or [])
        if isinstance(row, (list, tuple)) and row and row[0]
    }
    if replan:
        # Mark freshness relative to the caller's schema, not relative to the
        # ranked prefix.  The flag is consumed by budgeting diagnostics and
        # lets a later prompt-budget pass protect the newly discovered rows.
        ranked = [
            item.model_copy(update={
                "newly_discovered": item.table_name.casefold()
                not in existing_name_lookup,
            })
            for item in ranked
        ]
    paths = await _connector_paths(
        stores,
        graph_id,
        [
            *[item.table_name for item in ranked[:Config.SCHEMA_MAX_ANCHORS]],
            *(
                [
                    str(row[0]) for row in (existing_tables or [])
                    if isinstance(row, (list, tuple)) and row and row[0]
                ]
                if replan else []
            ),
        ],
        Config.SCHEMA_CONNECTOR_MAX_HOPS,
    )
    score_by_name = {item.table_name: item.score for item in ranked}
    scored_paths = []
    for path in paths:
        source_score = max(0.0, score_by_name.get(path.source_anchor, 0.0))
        target_score = max(0.0, score_by_name.get(path.target_anchor, 0.0))
        path_score = (
            math.sqrt(source_score * target_score)
            / max(1, path.edge_count)
            * path.confidence
        )
        scored_paths.append(path.model_copy(update={"path_score": path_score}))
    paths = scored_paths
    selected, selected_paths, table_truncated = select_topology_aware(
        ranked,
        paths,
        max_tables=Config.SCHEMA_MAX_TABLES,
        max_anchors=Config.SCHEMA_MAX_ANCHORS,
        max_connectors=Config.SCHEMA_MAX_CONNECTORS,
        protected_table_names=[
            str(row[0]) for row in (existing_tables or [])
            if isinstance(row, (list, tuple)) and row and row[0]
        ],
        min_new_anchors=1 if replan else 0,
    )
    names = [item.table_name for item in selected]
    rows = await _table_details(stores, graph_id, names)
    connector_names = {
        name for item in selected for name in (item.table_name,)
        if "connector" in item.roles
    }
    protected_prompt_names = set(connector_names)
    if replan:
        protected_prompt_names.update(
            item.table_name
            for item in selected
            if (
                item.table_name.casefold() not in existing_name_lookup
                or "neighbor" in item.roles
            )
        )
    # Vector evidence can miss an explicit column mention (notably on wide
    # tables).  Reuse only the already selected table details for this small
    # lexical protection pass: it never changes table ranking/RRF and never
    # performs another metadata lookup.  Append these columns after vector
    # hits so the established route priority remains deterministic.
    lexical_columns_by_table = _lexical_column_protection(
        rows,
        raw_query=raw_query,
        table_descriptions=table_descriptions,
        column_descriptions=column_descriptions,
    )
    if lexical_columns_by_table:
        lexical_lookup = {
            table.casefold(): columns
            for table, columns in lexical_columns_by_table.items()
        }
        selected = [
            item.model_copy(update={
                "matched_columns": tuple(dict.fromkeys((
                    *item.matched_columns,
                    *lexical_lookup.get(item.table_name.casefold(), ()),
                )))
            })
            for item in selected
        ]
    protected_columns_by_table: dict[str, tuple[str, ...]] = {}
    for item in selected:
        columns = tuple(dict.fromkeys(
            str(column) for column in item.matched_columns[:32] if column
        ))
        if columns:
            protected_columns_by_table[item.table_name] = columns
    budget_result = _apply_prompt_budget(
        rows,
        connector_names,
        protected_table_names=protected_prompt_names,
        protected_columns_by_table=protected_columns_by_table,
        return_diagnostics=True,
    )
    if isinstance(budget_result, tuple) and len(budget_result) == 3:
        rows, prompt_truncated, budget_diagnostics = budget_result
    else:  # compatibility with injected pre-column budget helpers
        rows, prompt_truncated = budget_result  # type: ignore[misc]
        budget_diagnostics = {
            "matched_column_refs": [],
            "protected_column_refs": [],
            "dropped_protected_column_refs": [],
            "matched_column_count": 0,
            "protected_column_count": 0,
            "dropped_protected_column_count": 0,
        }
    selected_names = {row[0] for row in rows}
    selected = [
        item for item in selected
        if item.table_name.casefold() in {name.casefold() for name in selected_names}
    ]
    counts: dict[str, int] = {}
    for item in evidence + neighbor_hits:
        counts[item.route] = counts.get(item.route, 0) + 1
    selected_counts = {
        "anchor": sum("anchor" in item.roles for item in selected),
        "connector": sum("connector" in item.roles for item in selected),
        "neighbor": sum("neighbor" in item.roles for item in selected),
        "new_anchor": sum(
            item.newly_discovered and "anchor" in item.roles
            for item in selected
        ),
    }
    previous_fingerprint = _fingerprint(existing_tables or [])
    schema_fingerprint = _fingerprint(rows)
    result = RankedSchemaResult(
        tables=rows,
        ranked_tables=selected,
        connector_paths=selected_paths,
        candidate_counts=counts,
        selected_counts=selected_counts,
        neighbor_fallback_used=bool(neighbor_hits),
        neighbor_fallback_attempted=neighbor_attempted,
        truncated=table_truncated or prompt_truncated,
        schema_fingerprint=schema_fingerprint,
        schema_fingerprint_changed=bool(rows) and (
            schema_fingerprint != previous_fingerprint
        ),
        stop_reason=None if rows else "no_ranked_schema",
        # Keep the complete set of matched protected candidates here.  The
        # prompt-budget diagnostics separately report which candidates were
        # emitted and which were dropped under the hard character/column
        # budget, so downstream replanning can still see the evidence that
        # motivated protection.
        protected_columns_by_table={
            table_name: tuple(table_columns)
            for table_name, table_columns in protected_columns_by_table.items()
        },
    )
    _record_trace({
        "retrieval_version": result.retrieval_version,
        "round": 1 if replan else 0,
        "candidate_counts": {
            **counts,
            "connector": len(paths),
        },
        "selected_counts": selected_counts,
        "neighbor_fallback_used": result.neighbor_fallback_used,
        "neighbor_fallback_attempted": neighbor_attempted,
        "schema_chars": len(json.dumps(rows, ensure_ascii=False, default=str)),
        "truncated": result.truncated,
        "schema_fingerprint_changed": bool(rows) and (
            result.schema_fingerprint != previous_fingerprint
        ),
        **budget_diagnostics,
        "protected_columns_by_table": {
            key: list(value) for key, value in result.protected_columns_by_table.items()
        },
        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        "stop_reason": result.stop_reason,
    })
    return result


__all__ = ["retrieve_schema_v2"]
