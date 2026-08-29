"""Auditable business-semantic catalog contracts and ports.

The catalog is deliberately kept separate from the Metric importer.  Metrics
have an existing Neo4j/Chroma implementation, while the five semantic object
types below need a stronger review and schema-version contract.  This module
therefore provides:

* immutable, bounded Pydantic domain objects;
* a preview -> confirm -> publish state machine;
* small graph/text storage protocols for future Neo4j/Chroma adapters; and
* a deterministic in-memory implementation suitable for tests and local
  development.

No external database client is imported here.  In particular, a model result
can only be put into a ``preview`` batch.  Publishing is possible only for a
human-confirmed batch whose schema fingerprint still matches the current
schema.
"""
# Immutable Pydantic contracts intentionally repeat their local model config.
# pylint: disable=duplicate-code
# The lifecycle service intentionally exposes the six-part batch transition
# contract (scope, fingerprint, entries plus optional audit fields).
# pylint: disable=too-many-arguments

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterable, Sequence
from typing import Any, Callable, ClassVar, Literal, Protocol, TypeAlias

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


CatalogStatus = Literal["preview", "confirmed", "published", "stale", "rejected"]
CatalogSourceKind = Literal["human", "import", "model", "benchmark", "system"]
CatalogCardinality = Literal[
    "one_to_one", "one_to_many", "many_to_one", "many_to_many", "unknown",
]
CatalogDirection = Literal["forward", "reverse", "bidirectional"]

_TEXT = Field(default="", max_length=4_096)
_NAME = Field(default="", max_length=256)
_ID = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=128)
_FINGERPRINT = Field(default="", max_length=128)


class CatalogError(ValueError):
    """Base error for catalog validation and lifecycle violations."""


class CatalogNotFoundError(CatalogError):
    """Raised when a requested catalog batch does not exist."""


class CatalogStateError(CatalogError):
    """Raised when a lifecycle transition is not allowed."""


class CatalogStaleError(CatalogStateError):
    """Raised when a batch was created for a different schema snapshot."""


class CatalogStorageError(CatalogError):
    """Raised when a graph or text port cannot complete an operation."""


class CatalogSource(BaseModel):
    """Auditable provenance for a semantic assertion.

    ``model`` is intentionally a first-class source kind: model suggestions
    may be previewed and reviewed, but the service never publishes a preview
    directly.  ``source_id`` can refer to an import, ticket, document, or
    request trace; it is not a place for credentials.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )

    kind: CatalogSourceKind = Field(
        default="human",
        validation_alias=AliasChoices("kind", "origin", "source_type"),
    )
    source_id: str | None = Field(default=None, max_length=256)
    label: str = Field(default="", max_length=256)
    uri: str | None = Field(default=None, max_length=512)
    author: str | None = Field(default=None, max_length=128)

    @property
    def origin(self) -> CatalogSourceKind:
        """Compatibility alias used by import and audit callers."""

        return self.kind


class CatalogEntry(BaseModel):
    """Shared immutable metadata for every semantic catalog object."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )

    object_type: ClassVar[str] = "catalog_entry"
    entry_id: str = _ID
    graph_id: str = Field(default="", max_length=256)
    name: str = _NAME
    version: int = Field(default=1, ge=1, le=1_000_000)
    source: CatalogSource = Field(default_factory=CatalogSource)
    status: CatalogStatus = "preview"
    schema_fingerprint: str = _FINGERPRINT
    stale: bool = False
    created_at_ms: int = Field(default_factory=lambda: int(time.time() * 1000), ge=0)
    reviewed_by: str | None = Field(default=None, max_length=128)
    reviewed_at_ms: int | None = Field(default=None, ge=0)
    review_note: str = Field(default="", max_length=1_024)

    @model_validator(mode="after")
    def validate_catalog_state(self) -> "CatalogEntry":
        if self.status == "published" and not self.schema_fingerprint:
            raise ValueError("published catalog entries require schema_fingerprint")
        if self.status == "stale" and not self.stale:
            raise ValueError("stale catalog entries must set stale=true")
        if self.status == "confirmed" and not self.reviewed_by:
            raise ValueError("confirmed catalog entries require reviewed_by")
        return self

    @property
    def review_status(self) -> CatalogStatus:
        """Human-readable alias for ``status`` used by callers."""

        return self.status

    @property
    def is_stale(self) -> bool:
        """Whether this entry must be excluded from prompt retrieval."""

        return self.stale or self.status == "stale"

    @property
    def object_key(self) -> str:
        """Stable replacement key; versions share one ``entry_id``."""

        return self.entry_id


class BusinessEntity(CatalogEntry):
    """A business entity mapped to one or more schema tables and keys."""

    object_type: ClassVar[str] = "business_entity"
    name: str = Field(min_length=1, max_length=256)
    synonyms: tuple[str, ...] = Field(default=(), max_length=64)
    description: str = _TEXT
    table_name: str | None = Field(default=None, max_length=256)
    table_names: tuple[str, ...] = Field(default=(), max_length=32)
    key_columns: tuple[str, ...] = Field(default=(), max_length=32)
    primary_key: tuple[str, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def validate_entity_mapping(self) -> "BusinessEntity":
        if not self.table_name and not self.table_names:
            raise ValueError("BusinessEntity requires table_name or table_names")
        return self


class BusinessTerm(CatalogEntry):
    """A reviewed business phrase and its definition or entity scope."""

    object_type: ClassVar[str] = "business_term"
    name: str = Field(min_length=1, max_length=256)
    synonyms: tuple[str, ...] = Field(default=(), max_length=64)
    definition: str = _TEXT
    entity_refs: tuple[str, ...] = Field(default=(), max_length=32)
    value_refs: tuple[str, ...] = Field(default=(), max_length=64)


class ValueMapping(CatalogEntry):
    """A natural-language value mapped to a reviewed database value."""

    object_type: ClassVar[str] = "value_mapping"
    column_ref: str = Field(
        default="", max_length=512,
        validation_alias=AliasChoices("column_ref", "column", "column_name"),
    )
    natural_value: str = Field(
        default="", max_length=256,
        validation_alias=AliasChoices("natural_value", "value", "label"),
    )
    mapped_value: str = Field(
        default="", max_length=256,
        validation_alias=AliasChoices("mapped_value", "code", "sql_value"),
    )
    operator: str = Field(default="=", max_length=32)
    aliases: tuple[str, ...] = Field(default=(), max_length=64)
    description: str = _TEXT

    @model_validator(mode="after")
    def validate_value_mapping(self) -> "ValueMapping":
        if not self.column_ref:
            raise ValueError("ValueMapping requires column_ref")
        if not self.natural_value:
            raise ValueError("ValueMapping requires natural_value")
        if not self.mapped_value:
            raise ValueError("ValueMapping requires mapped_value")
        return self


class RelationshipMeaning(CatalogEntry):
    """A reviewed business meaning and join direction between entities."""

    object_type: ClassVar[str] = "relationship_meaning"
    name: str = Field(min_length=1, max_length=256)
    left_entity: str = Field(min_length=1, max_length=256)
    right_entity: str = Field(min_length=1, max_length=256)
    left_table: str = Field(default="", max_length=256)
    right_table: str = Field(default="", max_length=256)
    left_column: str = Field(default="", max_length=256)
    right_column: str = Field(default="", max_length=256)
    join_condition: str = Field(default="", max_length=768)
    cardinality: CatalogCardinality = "unknown"
    direction: CatalogDirection = "bidirectional"
    description: str = _TEXT


class TimeSemantics(CatalogEntry):
    """A reviewed business-time interpretation for a schema column."""

    object_type: ClassVar[str] = "time_semantics"
    name: str = Field(min_length=1, max_length=256)
    entity: str = Field(default="", max_length=256)
    time_column: str = Field(min_length=1, max_length=512)
    role: str = Field(default="event_time", max_length=64)
    grain: str = Field(default="", max_length=64)
    timezone: str = Field(default="UTC", max_length=64)
    expression: str = Field(default="", max_length=768)
    is_default: bool = False
    description: str = _TEXT


CatalogEntryType: TypeAlias = (
    BusinessEntity | BusinessTerm | ValueMapping | RelationshipMeaning | TimeSemantics
)


class CatalogBatch(BaseModel):
    """An atomic review unit holding one schema-scoped catalog version."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )

    batch_id: str = _ID
    graph_id: str = Field(min_length=1, max_length=256)
    schema_fingerprint: str = Field(min_length=1, max_length=128)
    status: CatalogStatus = "preview"
    entries: tuple[CatalogEntryType, ...] = Field(min_length=1, max_length=512)
    created_at_ms: int = Field(default_factory=lambda: int(time.time() * 1000), ge=0)
    confirmed_by: str | None = Field(default=None, max_length=128)
    confirmed_at_ms: int | None = Field(default=None, ge=0)
    published_at_ms: int | None = Field(default=None, ge=0)
    review_note: str = Field(default="", max_length=1_024)

    @model_validator(mode="after")
    def validate_batch_contract(self) -> "CatalogBatch":
        if len({item.entry_id for item in self.entries}) != len(self.entries):
            raise ValueError("catalog batch cannot contain duplicate entry_id values")
        for item in self.entries:
            if item.graph_id != self.graph_id:
                raise ValueError("all catalog entries must use the batch graph_id")
            if item.schema_fingerprint != self.schema_fingerprint:
                raise ValueError("all catalog entries must use the batch schema_fingerprint")
            if self.status in {"published", "stale"} and item.status not in {"published", "stale"}:
                raise ValueError("published/stale batch entries must have matching status")
        if self.status == "confirmed" and not self.confirmed_by:
            raise ValueError("confirmed catalog batches require confirmed_by")
        return self

    @property
    def review_status(self) -> CatalogStatus:
        """Compatibility alias for lifecycle consumers."""

        return self.status

    @property
    def is_stale(self) -> bool:
        return self.status == "stale" or any(item.is_stale for item in self.entries)


class SemanticCatalogGraphPort(Protocol):
    """Authoritative relation/version port, intended for a future Neo4j adapter."""

    def save_batch(self, batch: CatalogBatch) -> None:
        """Create or replace a graph-side batch record."""

    def get_batch(self, batch_id: str) -> CatalogBatch | None:
        """Read one batch by id."""

    def all_batches(self, graph_id: str) -> Sequence[CatalogBatch]:
        """Read all batches for one graph, newest first or stable order."""

    def next_version(self, entry: CatalogEntryType) -> int:
        """Return the next version for an entry replacement key."""


class SemanticCatalogTextPort(Protocol):
    """Search-text port, intended for a future Chroma adapter."""

    def upsert(self, entries: Sequence[CatalogEntryType]) -> None:
        """Index published entry text and metadata."""

    def remove(self, entries: Sequence[CatalogEntryType]) -> None:
        """Remove stale/unpublished entries from the retrieval index."""

    def search(
        self,
        query: str,
        *,
        graph_id: str,
        schema_fingerprint: str,
        limit: int,
    ) -> Sequence[CatalogEntryType]:
        """Return published, schema-matching entries by descending score."""


# Explicit names make the intended eventual adapters obvious without claiming
# that Neo4j or Chroma support is already implemented in this module.
Neo4jSemanticCatalogPort = SemanticCatalogGraphPort
ChromaSemanticCatalogPort = SemanticCatalogTextPort
CatalogGraphPort = SemanticCatalogGraphPort
CatalogTextPort = SemanticCatalogTextPort


def _entry_text(entry: CatalogEntryType) -> str:
    """Render bounded semantic fields into deterministic retrieval text."""

    values: list[str] = [f"type={entry.object_type}", f"name={entry.name}"]
    if isinstance(entry, BusinessEntity):
        values.extend(("synonyms=" + " ".join(entry.synonyms), entry.description))
        values.extend(entry.table_names)
        if entry.table_name:
            values.append(entry.table_name)
        values.extend(entry.key_columns)
        values.extend(entry.primary_key)
    elif isinstance(entry, BusinessTerm):
        values.extend(("synonyms=" + " ".join(entry.synonyms), entry.definition))
        values.extend(entry.entity_refs)
        values.extend(entry.value_refs)
    elif isinstance(entry, ValueMapping):
        values.extend((entry.column_ref, entry.natural_value, entry.mapped_value, entry.description))
        values.extend(entry.aliases)
    elif isinstance(entry, RelationshipMeaning):
        values.extend((
            entry.name, entry.left_entity, entry.right_entity,
            entry.left_table, entry.right_table, entry.left_column,
            entry.right_column, entry.join_condition, entry.description,
        ))
    elif isinstance(entry, TimeSemantics):
        values.extend((
            entry.name, entry.entity, entry.time_column, entry.role,
            entry.grain, entry.timezone, entry.expression, entry.description,
        ))
    return " ".join(item for item in values if item).strip()


def format_catalog_entry(entry: CatalogEntryType) -> str:
    """Human/model-readable rendering used inside a labelled prompt block."""

    return f"[{entry.object_type}] {_entry_text(entry)} (v{entry.version})"


def _query_tokens(value: str) -> set[str]:
    return {
        token for token in re.findall(r"[\w]+", str(value or "").lower())
        if len(token) > 1
    }


class InMemorySemanticCatalogStore:
    """Deterministic graph + text adapter for tests and local development.

    This class is intentionally not a Neo4j or Chroma emulator.  It stores
    authoritative batches in a dictionary and performs a small lexical search
    over published text.  Production adapters can implement the two Protocols
    independently and inject them into :class:`SemanticCatalogService`.
    """

    def __init__(self) -> None:
        self._batches: dict[str, CatalogBatch] = {}
        self._documents: dict[str, tuple[CatalogEntryType, str]] = {}

    # Graph port ---------------------------------------------------------
    def save_batch(self, batch: CatalogBatch) -> None:
        self._batches[batch.batch_id] = batch

    def get_batch(self, batch_id: str) -> CatalogBatch | None:
        return self._batches.get(batch_id)

    def all_batches(self, graph_id: str) -> Sequence[CatalogBatch]:
        return tuple(
            batch for batch in self._batches.values()
            if batch.graph_id == graph_id
        )

    def next_version(self, entry: CatalogEntryType) -> int:
        versions = [
            item.version
            for batch in self._batches.values()
            if batch.graph_id == entry.graph_id
            for item in batch.entries
            if item.entry_id == entry.entry_id
        ]
        return max(versions, default=0) + 1

    # Text port ----------------------------------------------------------
    def upsert(self, entries: Sequence[CatalogEntryType]) -> None:
        for entry in entries:
            self._documents[entry.entry_id] = (entry, _entry_text(entry))

    def remove(self, entries: Sequence[CatalogEntryType]) -> None:
        for entry in entries:
            self._documents.pop(entry.entry_id, None)

    def search(
        self,
        query: str,
        *,
        graph_id: str,
        schema_fingerprint: str,
        limit: int,
    ) -> Sequence[CatalogEntryType]:
        query_tokens = _query_tokens(query)
        scored: list[tuple[float, int, CatalogEntryType]] = []
        for entry, text in self._documents.values():
            if entry.graph_id != graph_id or entry.schema_fingerprint != schema_fingerprint:
                continue
            if entry.status != "published" or entry.is_stale:
                continue
            text_tokens = _query_tokens(text)
            overlap = len(query_tokens & text_tokens)
            score = overlap / max(len(query_tokens), 1)
            if score > 0 or not query_tokens:
                scored.append((score, -entry.version, entry))
        scored.sort(key=lambda item: (-item[0], item[1], item[2].entry_id))
        return tuple(item[2] for item in scored[:max(0, int(limit))])

    # Convenience methods used by the service/Builder -------------------
    def list_published(self, graph_id: str, schema_fingerprint: str) -> Sequence[CatalogEntryType]:
        result = [
            entry for batch in self.all_batches(graph_id)
            if batch.status == "published" and batch.schema_fingerprint == schema_fingerprint
            for entry in batch.entries
            if entry.status == "published" and not entry.is_stale
        ]
        return tuple(result)


class SemanticCatalogService:
    """Review-gated service coordinating authoritative and text ports."""

    def __init__(
        self,
        graph_port: SemanticCatalogGraphPort | None = None,
        text_port: SemanticCatalogTextPort | None = None,
        *,
        clock: Callable[[], int] | None = None,
    ) -> None:
        default_store = InMemorySemanticCatalogStore()
        self.graph_port = graph_port or default_store
        self.text_port = text_port or (
            default_store if graph_port is None else InMemorySemanticCatalogStore()
        )
        self._clock = clock or (lambda: int(time.time() * 1000))

    def _get(self, batch_id: str) -> CatalogBatch:
        batch = self.graph_port.get_batch(batch_id)
        if batch is None:
            raise CatalogNotFoundError(f"catalog batch {batch_id!r} was not found")
        return batch

    @staticmethod
    def _revalidate(entry: CatalogEntryType, **updates: Any) -> CatalogEntryType:
        payload = entry.model_dump(mode="python")
        payload.update(updates)
        return type(entry).model_validate(payload)

    def create_preview(
        self,
        graph_id: str,
        schema_fingerprint: str,
        entries: Iterable[CatalogEntryType],
        *,
        batch_id: str | None = None,
        source: CatalogSource | None = None,
        created_by: str | None = None,
    ) -> CatalogBatch:
        """Create a draft batch; this is the only model-output entry point."""

        if not str(graph_id or "").strip():
            raise CatalogError("graph_id is required")
        if not str(schema_fingerprint or "").strip():
            raise CatalogError("schema_fingerprint is required")
        raw_entries = tuple(entries)
        if not raw_entries:
            raise CatalogError("a catalog preview must contain at least one entry")
        now = int(self._clock())
        prepared: list[CatalogEntryType] = []
        for raw in raw_entries:
            if not isinstance(raw, (BusinessEntity, BusinessTerm, ValueMapping, RelationshipMeaning, TimeSemantics)):
                raise CatalogError("catalog preview contains an unsupported entry type")
            if raw.status not in {"preview", "rejected"}:
                raise CatalogStateError("only preview/rejected entries may enter a preview")
            if raw.source.kind == "model" and source is not None and source.kind != "model":
                # Retain the strongest provenance; callers cannot relabel a
                # model proposal as human-authored while constructing a batch.
                raise CatalogStateError("model provenance cannot be downgraded to another source")
            entry_source = source or raw.source
            if raw.source.kind == "model":
                entry_source = raw.source
            # Resolve the scope before asking the graph port for a replacement
            # version.  Draft objects are commonly created without graph_id;
            # using the unscoped object here would make every replacement look
            # like version one in the in-memory adapter.
            scoped_raw = self._revalidate(raw, graph_id=graph_id)
            version = self.graph_port.next_version(scoped_raw)
            prepared.append(self._revalidate(
                raw,
                graph_id=graph_id,
                version=version,
                source=entry_source,
                status="preview",
                schema_fingerprint=schema_fingerprint,
                stale=False,
                created_at_ms=now,
                reviewed_by=None,
                reviewed_at_ms=None,
                review_note=(f"created_by={created_by}" if created_by else ""),
            ))
        batch = CatalogBatch(
            batch_id=batch_id or uuid.uuid4().hex,
            graph_id=graph_id,
            schema_fingerprint=schema_fingerprint,
            status="preview",
            entries=tuple(prepared),
            created_at_ms=now,
        )
        self.graph_port.save_batch(batch)
        return batch

    # Short aliases are useful for HTTP/CLI callers while keeping the state
    # machine explicit in the canonical method names.
    preview = create_preview

    def confirm(
        self,
        batch_id: str,
        reviewer: str,
        *,
        review_note: str = "",
    ) -> CatalogBatch:
        """Mark a preview as human-confirmed; no text index write occurs yet."""

        batch = self._get(batch_id)
        reviewer = str(reviewer or "").strip()
        if batch.status != "preview":
            raise CatalogStateError(f"cannot confirm batch in {batch.status!r} state")
        if not reviewer:
            raise CatalogStateError("reviewer is required to confirm a catalog preview")
        now = int(self._clock())
        entries = tuple(self._revalidate(
            item,
            status="confirmed",
            reviewed_by=reviewer,
            reviewed_at_ms=now,
            review_note=review_note[:1_024],
        ) for item in batch.entries)
        confirmed = CatalogBatch(
            batch_id=batch.batch_id,
            graph_id=batch.graph_id,
            schema_fingerprint=batch.schema_fingerprint,
            status="confirmed",
            entries=entries,
            created_at_ms=batch.created_at_ms,
            confirmed_by=reviewer,
            confirmed_at_ms=now,
            review_note=review_note[:1_024],
        )
        self.graph_port.save_batch(confirmed)
        return confirmed

    def publish(
        self,
        batch_id: str,
        *,
        current_schema_fingerprint: str | None = None,
    ) -> CatalogBatch:
        """Publish only a confirmed, schema-current batch and index its text."""

        batch = self._get(batch_id)
        if batch.status != "confirmed":
            raise CatalogStateError(
                "catalog publish requires a human-confirmed preview; "
                f"current state is {batch.status!r}"
            )
        expected = current_schema_fingerprint or batch.schema_fingerprint
        if expected != batch.schema_fingerprint:
            self._mark_batch_stale(batch, expected)
            raise CatalogStaleError("catalog schema_fingerprint no longer matches current schema")
        if not batch.confirmed_by:
            raise CatalogStateError("catalog publish requires confirmed_by")
        for item in batch.entries:
            if item.status != "confirmed" or item.is_stale:
                raise CatalogStateError("catalog publish requires all entries to be confirmed and fresh")
            if item.source.kind == "model":
                # A model-origin entry can be published after the explicit
                # human confirmation above, never directly from preview.
                if not batch.confirmed_by:
                    raise CatalogStateError("model-origin entries require explicit human confirmation")
        now = int(self._clock())
        entries = tuple(self._revalidate(
            item,
            status="published",
            stale=False,
        ) for item in batch.entries)
        published = CatalogBatch(
            batch_id=batch.batch_id,
            graph_id=batch.graph_id,
            schema_fingerprint=batch.schema_fingerprint,
            status="published",
            entries=entries,
            created_at_ms=batch.created_at_ms,
            confirmed_by=batch.confirmed_by,
            confirmed_at_ms=batch.confirmed_at_ms,
            published_at_ms=now,
            review_note=batch.review_note,
        )
        self.graph_port.save_batch(published)
        try:
            self.text_port.upsert(published.entries)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # pragma: no cover - injected adapter failure
            raise CatalogStorageError("catalog text index update failed") from exc
        return published

    def _mark_batch_stale(self, batch: CatalogBatch, current_fingerprint: str) -> CatalogBatch:
        entries = tuple(self._revalidate(item, status="stale", stale=True) for item in batch.entries)
        stale_batch = CatalogBatch(
            batch_id=batch.batch_id,
            graph_id=batch.graph_id,
            schema_fingerprint=batch.schema_fingerprint,
            status="stale",
            entries=entries,
            created_at_ms=batch.created_at_ms,
            confirmed_by=batch.confirmed_by,
            confirmed_at_ms=batch.confirmed_at_ms,
            review_note=(
                f"stale: current_schema_fingerprint={str(current_fingerprint)[:128]}"
            ),
        )
        self.graph_port.save_batch(stale_batch)
        try:
            self.text_port.remove(stale_batch.entries)
        except Exception:  # pylint: disable=broad-exception-caught
            # pragma: no cover - injected adapter failure
            pass
        return stale_batch

    def mark_stale(self, graph_id: str, current_schema_fingerprint: str) -> int:
        """Mark published batches from older schema snapshots stale."""

        changed = 0
        for batch in tuple(self.graph_port.all_batches(graph_id)):
            if batch.status == "published" and batch.schema_fingerprint != current_schema_fingerprint:
                self._mark_batch_stale(batch, current_schema_fingerprint)
                changed += len(batch.entries)
        return changed

    def get_published(
        self,
        graph_id: str,
        schema_fingerprint: str,
    ) -> tuple[CatalogEntryType, ...]:
        """Return only fresh published entries for the requested schema."""

        if not graph_id or not schema_fingerprint:
            return ()
        result: list[CatalogEntryType] = []
        for batch in self.graph_port.all_batches(graph_id):
            if batch.status != "published" or batch.schema_fingerprint != schema_fingerprint:
                continue
            result.extend(item for item in batch.entries if item.status == "published" and not item.is_stale)
        result.sort(key=lambda item: (item.object_type, item.name, -item.version, item.entry_id))
        return tuple(result)

    def search_published(
        self,
        query: str,
        *,
        graph_id: str,
        schema_fingerprint: str,
        limit: int = 8,
    ) -> tuple[CatalogEntryType, ...]:
        """Search the text port and re-apply the authoritative graph gate."""

        candidates = self.text_port.search(
            query,
            graph_id=graph_id,
            schema_fingerprint=schema_fingerprint,
            limit=max(0, min(int(limit), 64)),
        )
        allowed = {
            (entry.entry_id, entry.version)
            for entry in self.get_published(graph_id, schema_fingerprint)
        }
        return tuple(
            entry for entry in candidates
            if (entry.entry_id, entry.version) in allowed
        )

    # Reader aliases used by SemanticContextBuilder dependency injection.
    retrieve = search_published
    read_published = get_published


__all__ = [
    "BusinessEntity",
    "BusinessTerm",
    "CatalogBatch",
    "CatalogCardinality",
    "CatalogDirection",
    "CatalogEntry",
    "CatalogEntryType",
    "CatalogError",
    "CatalogGraphPort",
    "CatalogNotFoundError",
    "CatalogSource",
    "CatalogStateError",
    "CatalogStatus",
    "CatalogStorageError",
    "CatalogStaleError",
    "CatalogTextPort",
    "ChromaSemanticCatalogPort",
    "InMemorySemanticCatalogStore",
    "Neo4jSemanticCatalogPort",
    "RelationshipMeaning",
    "SemanticCatalogGraphPort",
    "SemanticCatalogService",
    "SemanticCatalogTextPort",
    "TimeSemantics",
    "ValueMapping",
    "format_catalog_entry",
]
