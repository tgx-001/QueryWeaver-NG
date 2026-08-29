"""Bounded contracts for schema retrieval evidence and selected topology."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


RetrievalRoute = Literal[
    "table_vector", "column_parent", "raw_query", "replan_table",
    "replan_column", "raw_query_column", "existing", "connector", "neighbor",
]


class RetrievalEvidence(BaseModel):
    """One rank signal without retaining the source query or embedding."""

    model_config = ConfigDict(frozen=True)
    table_name: str = Field(min_length=1, max_length=256)
    # For column-vector evidence this is the concrete column that matched;
    # table-vector/topology signals deliberately leave it unset.
    column_name: Optional[str] = Field(default=None, max_length=256)
    route: RetrievalRoute
    source_id: str = Field(min_length=1, max_length=128)
    rank: int = Field(ge=1)
    distance: Optional[float] = None
    similarity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    # These fields make the provenance useful for offline diagnostics while
    # keeping the user question, descriptions and embeddings out of state.
    query_index: Optional[int] = Field(default=None, ge=0)
    seed_table: Optional[str] = Field(default=None, max_length=256)
    seed_pair: Optional[tuple[str, str]] = None
    path_length: Optional[int] = Field(default=None, ge=1)
    retrieval_round: int = Field(default=0, ge=0)


class ConnectorPath(BaseModel):
    """A bounded table path connecting two semantic anchors."""

    model_config = ConfigDict(frozen=True)
    source_anchor: str
    target_anchor: str
    table_path: tuple[str, ...]
    edge_count: int = Field(ge=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    path_score: float = Field(default=0.0, ge=0.0)


class RankedTable(BaseModel):
    """A table candidate with its fused score and provenance."""

    model_config = ConfigDict(frozen=True)
    table_name: str
    score: float = Field(ge=0.0)
    roles: tuple[Literal["anchor", "connector", "neighbor"], ...] = ("anchor",)
    evidence: tuple[RetrievalEvidence, ...] = ()
    matched_columns: tuple[str, ...] = ()
    source_ranks: dict[str, int] = Field(default_factory=dict)
    required_by_paths: tuple[str, ...] = ()
    newly_discovered: bool = False


class RankedSchemaResult(BaseModel):
    """Retriever result plus safe, serializable diagnostics."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    tables: list[list[Any]] = Field(default_factory=list)
    ranked_tables: list[RankedTable] = Field(default_factory=list)
    connector_paths: list[ConnectorPath] = Field(default_factory=list)
    candidate_counts: dict[str, int] = Field(default_factory=dict)
    selected_counts: dict[str, int] = Field(default_factory=dict)
    retrieval_version: str = "schema-retrieval-v2"
    neighbor_fallback_used: bool = False
    neighbor_fallback_attempted: bool = False
    truncated: bool = False
    schema_fingerprint: str = ""
    schema_fingerprint_changed: bool = False
    stop_reason: Optional[str] = None
    # Concrete columns that the vector retrieval protected for prompt
    # allocation, keyed by canonical table name.  Values are bounded tuples
    # so this metadata is safe to carry through Pipeline state/Trace.
    protected_columns_by_table: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    @staticmethod
    def _safe_column_ref(table: Any, column: Any) -> Optional[str]:
        """Return an identifier-only ``table.column`` diagnostic reference.

        Retrieval metadata may cross a provider boundary and should never
        carry arbitrary descriptions, SQL, or multiline text.  Real schema
        identifiers in this project are deliberately restricted to the same
        bounded alphabet used by the trace adapter.
        """

        table_text = str(table or "").strip()
        column_text = str(column or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_$-]{1,96}", table_text):
            return None
        if not re.fullmatch(r"[A-Za-z0-9_$-]{1,96}", column_text):
            return None
        return f"{table_text}.{column_text}"

    def safe_metadata(self) -> dict[str, Any]:
        """Return bounded diagnostics suitable for Pipeline state/Trace."""

        matched_refs: list[str] = []
        protected_refs: list[str] = []
        protected_by_table: dict[str, list[str]] = {}
        # Keep the concrete column evidence separately from the prompt
        # allocation result.  ``protected_column_refs`` means a candidate
        # selected for protection and may be a strict subset of all matched
        # columns after the table/column budget is applied.  The ranked table
        # payload is intentionally bounded and sanitized at the same
        # provider boundary.
        for item in self.ranked_tables[:64]:
            for column in item.matched_columns[:32]:
                ref = self._safe_column_ref(item.table_name, column)
                if ref is not None and ref not in matched_refs:
                    matched_refs.append(ref)
                if len(matched_refs) >= 128:
                    break
            if len(matched_refs) >= 128:
                break
        for table, columns in list(self.protected_columns_by_table.items())[:64]:
            safe_columns: list[str] = []
            values = [columns] if isinstance(columns, str) else columns
            for column in (values or ())[:32]:
                ref = self._safe_column_ref(table, column)
                if ref is None:
                    continue
                # ``protected_columns_by_table`` is an internal contract
                # consumed by the re-budget pass: keep its values as pure
                # column identifiers.  The flattened refs are the separate
                # trace-facing representation.
                column_text = ref.rsplit(".", 1)[-1]
                if column_text.casefold() not in {
                    item.casefold() for item in safe_columns
                }:
                    safe_columns.append(column_text)
                if len(protected_refs) < 128 and ref not in protected_refs:
                    protected_refs.append(ref)
            if safe_columns:
                protected_by_table[str(table)] = safe_columns

        return {
            "retrieval_version": self.retrieval_version,
            "candidate_counts": dict(self.candidate_counts),
            "selected_counts": dict(self.selected_counts),
            "ranked_tables": [
                {
                    "table_name": item.table_name,
                    "score": round(item.score, 8),
                    "roles": list(item.roles),
                    "sources": sorted({e.route for e in item.evidence}),
                    "matched_columns": [
                        column for column in item.matched_columns[:32]
                        if self._safe_column_ref(item.table_name, column)
                    ],
                    "source_ranks": dict(item.source_ranks),
                    "required_by_paths": list(item.required_by_paths),
                    "newly_discovered": item.newly_discovered,
                }
                for item in self.ranked_tables[:64]
            ],
            "connector_paths": [
                {
                    "source_anchor": item.source_anchor,
                    "target_anchor": item.target_anchor,
                    "table_path": list(item.table_path),
                    "edge_count": item.edge_count,
                }
                for item in self.connector_paths[:32]
            ],
            "neighbor_fallback_used": self.neighbor_fallback_used,
            "neighbor_fallback_attempted": self.neighbor_fallback_attempted,
            "truncated": self.truncated,
            "schema_fingerprint": self.schema_fingerprint,
            "schema_fingerprint_changed": self.schema_fingerprint_changed,
            "stop_reason": self.stop_reason,
            "matched_column_refs": matched_refs[:128],
            "protected_column_refs": protected_refs,
            "protected_columns_by_table": protected_by_table,
        }
