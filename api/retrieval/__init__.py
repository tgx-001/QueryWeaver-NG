"""Evidence-preserving schema retrieval primitives."""

from .budget import select_topology_aware
from .fusion import gate_hits, weighted_rrf
from .models import ConnectorPath, RankedSchemaResult, RankedTable, RetrievalEvidence
from .schema_fallback import (
    SchemaFallbackResult,
    budget_schema_source,
    fetch_schema_fallback,
    fetch_schema_from_loader,
)

__all__ = [
    "ConnectorPath",
    "RankedSchemaResult",
    "RankedTable",
    "RetrievalEvidence",
    "gate_hits",
    "select_topology_aware",
    "weighted_rrf",
    "SchemaFallbackResult",
    "budget_schema_source",
    "fetch_schema_fallback",
    "fetch_schema_from_loader",
]
