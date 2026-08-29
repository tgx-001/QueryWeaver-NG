"""Topology-aware table budgeting for ranked schema candidates."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .models import ConnectorPath, RankedTable, RetrievalEvidence


def _best_paths(paths: Iterable[ConnectorPath]) -> dict[frozenset[str], ConnectorPath]:
    grouped: dict[frozenset[str], list[ConnectorPath]] = defaultdict(list)
    for path in paths:
        grouped[frozenset((path.source_anchor, path.target_anchor))].append(path)
    return {
        pair: min(
            candidates,
            key=lambda item: (
                -item.path_score,
                item.edge_count,
                -item.confidence,
                tuple(name.lower() for name in item.table_path),
            ),
        )
        for pair, candidates in grouped.items()
    }


def select_topology_aware(  # pylint: disable=too-many-arguments,too-many-locals,too-many-branches,too-many-statements
    ranked: Iterable[RankedTable],
    paths: Iterable[ConnectorPath],
    *,
    max_tables: int,
    max_anchors: int,
    max_connectors: int,
    protected_anchors: int = 1,
    protected_table_names: Iterable[str] = (),
    min_new_anchors: int = 0,
) -> tuple[list[RankedTable], list[ConnectorPath], bool]:
    """Select anchors without allowing ordinary Top-N to drop bridge tables."""

    if max_tables < 1:
        raise ValueError("max_tables must be positive")
    ordered = list(ranked)
    min_new_anchors = max(0, int(min_new_anchors))
    best_paths = _best_paths(paths)
    chosen: list[RankedTable] = []
    chosen_paths: dict[frozenset[str], ConnectorPath] = {}
    connectors: set[str] = set()
    protected_names = {str(name) for name in protected_table_names if name}

    if not min_new_anchors:
        # Existing schema rows are already part of the prompt during a
        # replan.  Preserve the historical selector exactly when no fresh
        # anchor quota is requested.
        eligible = list(ordered[:max_anchors])
        eligible_names = {item.table_name for item in eligible}
        for candidate in ordered:
            if candidate.table_name in protected_names and candidate.table_name not in eligible_names:
                eligible.append(candidate)
                eligible_names.add(candidate.table_name)
        candidates = sorted(
            eligible,
            key=lambda item: (item.table_name not in protected_names, -item.score,
                              item.table_name.lower()),
        )
        anchor_limit = min(max_tables, max(max_anchors, len(protected_names)))
    else:
        # A replan must make room for at least one fresh semantic anchor.  Use
        # all bounded ranked candidates as the fresh pool; the ordinary
        # max_anchors prefix alone can be saturated by protected rows.  The
        # target grows only when the protected set already fills the normal
        # anchor budget, and remains capped by max_tables.
        protected_lookup = {name.casefold() for name in protected_names}
        protected_candidates = [
            item for item in ordered
            if item.table_name.casefold() in protected_lookup
        ]
        candidates = sorted(
            ordered,
            key=lambda item: (
                item.table_name.casefold() not in protected_lookup,
                -item.score,
                item.table_name.lower(),
            ),
        )
        anchor_limit = min(
            max_tables,
            max(max_anchors, len(protected_candidates) + min_new_anchors),
        )
    for candidate in candidates:
        if len(chosen) >= anchor_limit:
            break
        trial = chosen + [candidate]
        trial_names = {item.table_name for item in trial}
        trial_paths = dict(chosen_paths)
        trial_connectors = set(connectors)
        for existing in chosen:
            pair = frozenset((existing.table_name, candidate.table_name))
            path = best_paths.get(pair)
            if path is None:
                continue
            trial_paths[pair] = path
            trial_connectors.update(set(path.table_path) - trial_names)
        feasible = (
            len(trial_connectors) <= max_connectors
            and len(trial_names | trial_connectors) <= max_tables
        )
        if feasible or len(chosen) < protected_anchors:
            chosen = trial
            chosen_paths = trial_paths
            connectors = trial_connectors

    if min_new_anchors:
        # If topology/table constraints caused every fresh candidate to be
        # skipped while protected rows filled the target, replace the lowest
        # priority non-essential protected anchor.  Recompute paths from the
        # resulting anchor set so connectors remain protected and bounded.
        protected_lookup = {name.casefold() for name in protected_names}

        def _fresh_count(items: Iterable[RankedTable]) -> int:
            return sum(
                item.table_name.casefold() not in protected_lookup
                for item in items
            )

        def _topology(items: list[RankedTable]):
            anchor_names = {item.table_name for item in items}
            path_map: dict[frozenset[str], ConnectorPath] = {}
            connector_names: set[str] = set()
            for left_index, left in enumerate(items):
                for right in items[left_index + 1:]:
                    pair = frozenset((left.table_name, right.table_name))
                    path = best_paths.get(pair)
                    if path is None:
                        continue
                    path_map[pair] = path
                    connector_names.update(set(path.table_path) - anchor_names)
            return path_map, connector_names

        if _fresh_count(chosen) < min_new_anchors:
            removable = sorted(
                (
                    item for item in chosen
                    if item.table_name.casefold() in protected_lookup
                ),
                key=lambda item: (item.score, item.table_name.lower()),
            )
            # Keep at least ``protected_anchors`` protected rows whenever
            # possible; dropping one is only a capacity escape hatch.
            protected_chosen_count = len(removable)
            for fresh in candidates:
                if fresh.table_name.casefold() in protected_lookup:
                    continue
                for old in removable:
                    if protected_chosen_count <= max(0, protected_anchors):
                        break
                    trial_chosen = [item for item in chosen if item is not old]
                    trial_chosen.append(fresh)
                    trial_paths, trial_connectors = _topology(trial_chosen)
                    trial_names = {item.table_name for item in trial_chosen}
                    if (
                        len(trial_connectors) <= max_connectors
                        and len(trial_names | trial_connectors) <= max_tables
                    ):
                        chosen = trial_chosen
                        chosen_paths = trial_paths
                        connectors = trial_connectors
                        protected_chosen_count -= 1
                        break
                if _fresh_count(chosen) >= min_new_anchors:
                    break
    selected: list[RankedTable] = list(chosen)
    anchor_names = {item.table_name for item in chosen}
    score_by_name = {item.table_name: item.score for item in ordered}
    ranked_by_name = {item.table_name: item for item in ordered}
    path_requirements: dict[str, list[str]] = defaultdict(list)
    for path in chosen_paths.values():
        path_id = f"{path.source_anchor}->{path.target_anchor}"
        for name in path.table_path[1:-1]:
            path_requirements.setdefault(name, []).append(path_id)
    for name in sorted(connectors - anchor_names):
        candidate = ranked_by_name.get(name)
        evidence = ()
        if candidate is not None:
            evidence = candidate.evidence
        connector_evidence = []
        for path_rank, path in enumerate(chosen_paths.values(), start=1):
            if name not in path.table_path[1:-1]:
                continue
            connector_evidence.append(RetrievalEvidence(
                table_name=name,
                route="connector",
                source_id=(
                    f"connector:{path.source_anchor}:{path.target_anchor}"
                ),
                rank=path_rank,
                similarity=min(1.0, path.path_score or path.confidence),
                seed_pair=(path.source_anchor, path.target_anchor),
                path_length=path.edge_count,
            ))
        roles = tuple(dict.fromkeys(
            (candidate.roles if candidate is not None else ()) + ("connector",)
        ))
        selected.append(RankedTable(
            table_name=name,
            score=score_by_name.get(name, 0.0),
            roles=roles or ("connector",),
            evidence=tuple(evidence) + tuple(connector_evidence),
            matched_columns=(candidate.matched_columns if candidate is not None else ()),
            source_ranks=(candidate.source_ranks if candidate is not None else {}),
            required_by_paths=tuple(path_requirements.get(name, ())),
            newly_discovered=(candidate.newly_discovered if candidate is not None else False),
        ))
    selected_names = {item.table_name for item in selected}
    truncated = (
        len(chosen) < min(len(ordered), max_anchors)
        or any(item.table_name not in selected_names for item in ordered)
    )
    return selected, list(chosen_paths.values()), truncated
