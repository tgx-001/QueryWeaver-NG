"""Versioned semantic contracts and deterministic SQL conformance checks.

The semantic package is deliberately independent from Pipeline V2.  It can be
used by the existing Analysis agent first (in observe mode) and wired into a
pipeline stage later without making the pipeline import an LLM client.
"""
# pylint: disable=duplicate-code

from .models import (
    AnalysisSelfCheck,
    SemanticContext,
    SemanticContextFragment,
    SemanticIntent,
    SemanticMetric,
    SemanticPredicate,
    SemanticProjection,
    SemanticSource,
    SemanticViolation,
)
from .catalog import (
    BusinessEntity,
    BusinessTerm,
    CatalogBatch,
    CatalogEntry,
    CatalogError,
    CatalogGraphPort,
    CatalogNotFoundError,
    CatalogSource,
    CatalogStateError,
    CatalogStaleError,
    CatalogStorageError,
    CatalogTextPort,
    ChromaSemanticCatalogPort,
    InMemorySemanticCatalogStore,
    Neo4jSemanticCatalogPort,
    RelationshipMeaning,
    SemanticCatalogGraphPort,
    SemanticCatalogService,
    SemanticCatalogTextPort,
    TimeSemantics,
    ValueMapping,
    format_catalog_entry,
)
from .context import SemanticContextBuilder
from .checker import SemanticCheckResult, SemanticChecker
from .repair import (
    SemanticRepairAgent,
    SemanticRepairError,
    SemanticRepairRequest,
    SemanticRepairResponse,
)

__all__ = [
    "AnalysisSelfCheck",
    "BusinessEntity",
    "BusinessTerm",
    "CatalogBatch",
    "CatalogEntry",
    "CatalogError",
    "CatalogGraphPort",
    "CatalogNotFoundError",
    "CatalogSource",
    "CatalogStateError",
    "CatalogStaleError",
    "CatalogStorageError",
    "CatalogTextPort",
    "ChromaSemanticCatalogPort",
    "InMemorySemanticCatalogStore",
    "Neo4jSemanticCatalogPort",
    "RelationshipMeaning",
    "SemanticCheckResult",
    "SemanticChecker",
    "SemanticCatalogGraphPort",
    "SemanticCatalogService",
    "SemanticCatalogTextPort",
    "SemanticRepairAgent",
    "SemanticRepairError",
    "SemanticRepairRequest",
    "SemanticRepairResponse",
    "SemanticContext",
    "SemanticContextBuilder",
    "SemanticContextFragment",
    "SemanticIntent",
    "SemanticMetric",
    "SemanticPredicate",
    "SemanticProjection",
    "SemanticSource",
    "SemanticViolation",
    "TimeSemantics",
    "ValueMapping",
    "format_catalog_entry",
]
