"""P1-A semantic catalog domain, lifecycle, and Builder integration tests."""

import pytest
from pydantic import ValidationError

from api.semantic import SemanticContextBuilder
from api.semantic.catalog import (
    BusinessEntity,
    BusinessTerm,
    CatalogSource,
    CatalogStateError,
    CatalogStaleError,
    InMemorySemanticCatalogStore,
    RelationshipMeaning,
    SemanticCatalogService,
    TimeSemantics,
    ValueMapping,
)


pytestmark = pytest.mark.unit


def _source(kind="human"):
    return CatalogSource(kind=kind, source_id="review-1", author="alice")


def _entity(*, entry_id="entity-1", source=None, status="preview"):
    return BusinessEntity(
        entry_id=entry_id,
        name="customer",
        synonyms=("client",),
        table_name="customers",
        primary_key=("customer_id",),
        source=source or _source(),
        status=status,
    )


def test_catalog_objects_are_bounded_immutable_and_versioned():
    entries = (
        _entity(),
        BusinessTerm(name="active", definition="A currently active customer."),
        ValueMapping(
            column_ref="customers.gender",
            natural_value="female",
            mapped_value="F",
        ),
        RelationshipMeaning(
            name="customer owns account",
            left_entity="customer",
            right_entity="account",
            left_table="customers",
            right_table="accounts",
            left_column="customer_id",
            right_column="customer_id",
            cardinality="one_to_many",
            direction="forward",
        ),
        TimeSemantics(
            name="customer creation time",
            entity="customer",
            time_column="customers.created_at",
            role="created_at",
            timezone="Asia/Shanghai",
        ),
    )
    assert all(item.version == 1 for item in entries)
    assert all(item.status == "preview" for item in entries)
    assert entries[0].review_status == "preview"
    with pytest.raises(ValidationError):
        entries[0].name = "changed"
    with pytest.raises(ValidationError):
        BusinessTerm(name="x" * 257)
    with pytest.raises(ValueError, match="table_name"):
        BusinessEntity(name="customer")


def test_preview_confirm_publish_is_human_gated_and_indexes_published_text():
    store = InMemorySemanticCatalogStore()
    service = SemanticCatalogService(store, store, clock=lambda: 100)
    preview = service.create_preview(
        "graph-1",
        "schema-v1",
        [_entity(source=_source("model"))],
    )
    assert preview.status == "preview"
    assert preview.entries[0].source.kind == "model"
    with pytest.raises(CatalogStateError, match="human-confirmed"):
        service.publish(preview.batch_id)

    confirmed = service.confirm(preview.batch_id, "reviewer-1", review_note="checked mapping")
    assert confirmed.status == "confirmed"
    assert confirmed.entries[0].reviewed_by == "reviewer-1"
    published = service.publish(
        preview.batch_id,
        current_schema_fingerprint="schema-v1",
    )
    assert published.status == "published"
    assert published.entries[0].status == "published"
    assert service.get_published("graph-1", "schema-v1")
    assert service.search_published(
        "client customer",
        graph_id="graph-1",
        schema_fingerprint="schema-v1",
    )[0].name == "customer"


def test_schema_fingerprint_mismatch_marks_confirmed_batch_stale_and_excludes_it():
    store = InMemorySemanticCatalogStore()
    service = SemanticCatalogService(store, store, clock=lambda: 100)
    preview = service.create_preview("graph-1", "schema-v1", [_entity()])
    service.confirm(preview.batch_id, "reviewer-1")
    with pytest.raises(CatalogStaleError):
        service.publish(preview.batch_id, current_schema_fingerprint="schema-v2")
    stale = store.get_batch(preview.batch_id)
    assert stale is not None
    assert stale.status == "stale"
    assert stale.entries[0].is_stale is True
    assert service.get_published("graph-1", "schema-v1") == ()

    preview2 = service.create_preview("graph-1", "schema-v1", [_entity(entry_id="entity-2")])
    service.confirm(preview2.batch_id, "reviewer-1")
    service.publish(preview2.batch_id)
    assert service.mark_stale("graph-1", "schema-v2") == 1
    assert service.get_published("graph-1", "schema-v1") == ()


def test_replacement_versions_increment_for_the_same_entry_id():
    store = InMemorySemanticCatalogStore()
    service = SemanticCatalogService(store, store, clock=lambda: 100)
    first = service.create_preview("graph-1", "schema-v1", [_entity()])
    service.confirm(first.batch_id, "reviewer-1")
    service.publish(first.batch_id)
    second = service.create_preview("graph-1", "schema-v1", [_entity()])
    assert second.entries[0].version == 2


def test_context_builder_consumes_only_fresh_published_catalog_when_enabled():
    store = InMemorySemanticCatalogStore()
    service = SemanticCatalogService(store, store, clock=lambda: 100)
    preview = service.create_preview("graph-1", "schema-v1", [_entity()])
    service.confirm(preview.batch_id, "reviewer-1")
    service.publish(preview.batch_id)

    disabled = SemanticContextBuilder(
        2_000,
        catalog_reader=service,
        catalog_enabled=False,
    ).build(
        "client count",
        graph_id="graph-1",
        schema_fingerprint="schema-v1",
    )
    assert disabled.semantic_catalog == ""

    enabled = SemanticContextBuilder(
        2_000,
        catalog_reader=service,
        catalog_enabled=True,
    ).build(
        "client count",
        graph_id="graph-1",
        schema_fingerprint="schema-v1",
    )
    assert "customer" in enabled.semantic_catalog
    assert '<semantic_catalog source="published">' in enabled.rendered

    service.mark_stale("graph-1", "schema-v2")
    stale_context = SemanticContextBuilder(
        2_000,
        catalog_reader=service,
        catalog_enabled=True,
    ).build(
        "client count",
        graph_id="graph-1",
        schema_fingerprint="schema-v1",
    )
    assert stale_context.semantic_catalog == ""
