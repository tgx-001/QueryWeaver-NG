"""Storage-agnostic schema synchronization job foundation."""

from .classification import FailureClassification, FailureClassifier
from .coordinator import (
    PreparedPayloadStoreProtocol,
    SchemaExtractorCallable,
    SchemaSyncCoordinator,
    SchemaSyncCoordinatorError,
)
from .models import FailureCategory, JobMode, JobStatus, SchemaSyncJob
from .storage_adapter import (
    ExistingStorageSyncJobAdapter,
    StorageSyncJobError,
    build_storage_sync_coordinator,
    make_storage_sync_coordinator,
)
from .store import (
    InMemoryPreparedPayloadStore,
    InMemorySchemaSyncJobStore,
    PreparedPayloadStore,
    SchemaJobStoreError,
    SchemaSyncJobStore,
)

__all__ = [
    "FailureCategory",
    "FailureClassification",
    "FailureClassifier",
    "ExistingStorageSyncJobAdapter",
    "InMemoryPreparedPayloadStore",
    "InMemorySchemaSyncJobStore",
    "JobMode",
    "JobStatus",
    "PreparedPayloadStore",
    "PreparedPayloadStoreProtocol",
    "SchemaExtractorCallable",
    "SchemaJobStoreError",
    "SchemaSyncCoordinator",
    "SchemaSyncCoordinatorError",
    "SchemaSyncJob",
    "SchemaSyncJobStore",
    "StorageSyncJobError",
    "build_storage_sync_coordinator",
    "make_storage_sync_coordinator",
]
