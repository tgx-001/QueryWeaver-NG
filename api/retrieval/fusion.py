"""Deterministic similarity gating and weighted reciprocal-rank fusion."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping, Optional

from .models import RankedTable, RetrievalEvidence


def gate_hits(
    hits: Iterable[RetrievalEvidence],
    *,
    minimum_similarity: Optional[float] = None,
    minimum_seeds: int = 2,
    maximum_seeds: int = 6,
    relative_margin: Optional[float] = None,
) -> list[RetrievalEvidence]:
    """Gate one ranked signal while retaining a minimum recall floor."""

    ordered = sorted(hits, key=lambda item: (item.rank, item.table_name.lower()))
    if not ordered:
        return []
    minimum_seeds = max(0, minimum_seeds)
    maximum_seeds = max(minimum_seeds, maximum_seeds)
    best = next((item.similarity for item in ordered if item.similarity is not None), None)
    selected: list[RetrievalEvidence] = []
    for item in ordered:
        keep_floor = len(selected) < minimum_seeds
        above_absolute = (
            minimum_similarity is None
            or item.similarity is None
            or item.similarity >= minimum_similarity
        )
        inside_margin = (
            relative_margin is None
            or best is None
            or item.similarity is None
            or best - item.similarity <= relative_margin
        )
        if keep_floor or (above_absolute and inside_margin):
            selected.append(item)
        if len(selected) >= maximum_seeds:
            break
    return selected


def weighted_rrf(
    hits: Iterable[RetrievalEvidence],
    *,
    weights: Mapping[str, float],
    rrf_k: int = 10,
) -> list[RankedTable]:
    """Fuse independent query/route rankings with deterministic tie breaks."""

    if rrf_k < 0:
        raise ValueError("rrf_k must be non-negative")
    scores: dict[str, float] = defaultdict(float)
    evidence: dict[str, list[RetrievalEvidence]] = defaultdict(list)
    display_names: dict[str, str] = {}
    # A parent table can be returned for several matching columns in the same
    # column-query result.  Keep every item as provenance, but let that one
    # source list contribute only its best rank.  Otherwise a wide table gets
    # an artificial RRF boost merely because it has more matching columns.
    best_by_signal: dict[tuple[str, str, str], RetrievalEvidence] = {}
    for hit in hits:
        table_key = hit.table_name.casefold()
        display_names.setdefault(table_key, hit.table_name)
        evidence[table_key].append(hit)
        signal = (hit.route, hit.source_id, table_key)
        previous = best_by_signal.get(signal)
        if previous is None or (
            hit.rank,
            -(hit.similarity if hit.similarity is not None else -1.0),
        ) < (
            previous.rank,
            -(previous.similarity if previous.similarity is not None else -1.0),
        ):
            best_by_signal[signal] = hit
    for (route, _source_id, table_name), hit in best_by_signal.items():
        weight = max(0.0, float(weights.get(route, 1.0)))
        scores[table_name] += weight / (rrf_k + hit.rank)
    ranked_tables: list[RankedTable] = []
    column_route_priority = {
        # A column hit generated from the current rewrite is the strongest
        # evidence for prompt protection.  Replan uses the same route with a
        # distinct name, while the raw question is an independent fallback.
        "column_parent": 0,
        "replan_column": 0,
        "raw_query_column": 1,
    }
    for name, score in sorted(
        scores.items(),
        key=lambda item: (-item[1], display_names.get(item[0], item[0]).lower()),
    ):
        table_evidence = evidence[name]
        best_columns: dict[str, RetrievalEvidence] = {}
        for item in table_evidence:
            if not item.column_name:
                continue
            key = item.column_name.casefold()
            previous = best_columns.get(key)
            if previous is None or (
                column_route_priority.get(item.route, 2),
                item.rank,
                -(item.similarity if item.similarity is not None else -1.0),
                item.column_name.casefold(),
            ) < (
                column_route_priority.get(previous.route, 2),
                previous.rank,
                -(previous.similarity if previous.similarity is not None else -1.0),
                previous.column_name.casefold(),
            ):
                best_columns[key] = item
        matched_columns = tuple(
            item.column_name for item in sorted(
                best_columns.values(),
                key=lambda item: (
                    column_route_priority.get(item.route, 2),
                    item.rank,
                    -(item.similarity if item.similarity is not None else -1.0),
                    item.column_name.casefold(),
                    item.column_name,
                ),
            )
        )
        ranked_tables.append(RankedTable(
            table_name=display_names.get(name, name),
            score=score,
            roles=("neighbor", "anchor")
            if any(item.route == "neighbor" for item in table_evidence)
            else ("anchor",),
            evidence=tuple(table_evidence),
            matched_columns=matched_columns,
            source_ranks={
                f"{item.route}:{item.source_id}": item.rank
                for item in best_by_signal.values()
                if item.table_name.casefold() == name
            },
        ))
    return ranked_tables
