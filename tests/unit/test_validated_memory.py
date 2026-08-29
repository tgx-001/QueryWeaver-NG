"""P1-D verified-example memory contract and in-memory adapter tests."""

import pytest

from api.memory.validated_memory import (
    InMemoryValidatedExampleStore,
    ValidatedExample,
    ValidatedExampleMemory,
    schema_fingerprint_from_tables,
)


pytestmark = pytest.mark.unit


def _example(**changes):
    payload = {
        "scope_id": "alice-sales",
        "schema_fingerprint": "schema-v1",
        "question_pattern": "count paid orders by month",
        "semantic_intent": {
            "operation": "select",
            "metrics": [{"name": "orders", "aggregation": "count"}],
        },
        "sql": "SELECT COUNT(*) FROM orders WHERE status = 'paid'",
        "source": "operator-review",
        "partition": "production",
        "review_status": "user_confirmed",
        "execution_succeeded": True,
    }
    payload.update(changes)
    return ValidatedExample(**payload)


def test_reviewed_successful_production_example_is_admitted_and_bounded():
    example = _example(
        sql="SELECT COUNT(*) FROM orders WHERE password = 'do-not-store'",
    )

    assert example.verified is True
    assert example.example_id
    assert "do-not-store" not in example.sql
    assert "REDACTED" in example.sql
    prompt = example.for_prompt()
    assert set(prompt) == {
        "example_id", "question_pattern", "semantic_intent", "sql",
        "source", "partition", "review_status", "version",
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"review_status": "auto_success", "partition": "production"},
        {"review_status": "unreviewed", "partition": "dev"},
        {"execution_succeeded": False},
        {"partition": "held_out"},
        {"partition": "bird_gold"},
        {"source": "evaluation-ground_truth"},
        {"healer_output": True, "review_status": "unreviewed"},
    ],
)
def test_unsafe_examples_are_rejected(changes):
    with pytest.raises(ValueError):
        _example(**changes)


def test_training_calibration_are_explicitly_allowed_without_review():
    for partition in ("training", "calibration"):
        example = _example(
            partition=partition,
            review_status="unreviewed",
            source=f"{partition}-fixture",
        )
        assert example.verified is True


def test_reviewed_healer_output_can_be_kept_but_unreviewed_output_cannot():
    example = _example(healer_output=True, review_status="human_reviewed")
    assert example.verified is True


@pytest.mark.asyncio
async def test_in_memory_store_filters_scope_and_stales_old_schema_on_recall():
    store = InMemoryValidatedExampleStore(max_examples=2, max_context_chars=2000)
    first = _example()
    assert await store.put(first) is True
    assert await store.recall(
        scope_id="alice-sales",
        schema_fingerprint="schema-v1",
        question_pattern="paid orders",
    ) == (first,)

    # A lookup against a new schema synchronizes lifecycle and cannot return
    # the old record, even before a replacement is written.
    assert await store.recall(
        scope_id="alice-sales",
        schema_fingerprint="schema-v2",
        question_pattern="paid orders",
    ) == ()
    assert store._records[first.example_id].example.stale is True

    replacement = _example(schema_fingerprint="schema-v2")
    assert await store.put(replacement) is True
    assert await store.recall(
        scope_id="alice-sales",
        schema_fingerprint="schema-v2",
        question_pattern="paid orders",
    ) == (replacement,)
    assert await store.recall(
        scope_id="other-scope",
        schema_fingerprint="schema-v2",
        question_pattern="paid orders",
    ) == ()


@pytest.mark.asyncio
async def test_facade_is_disabled_by_default_and_renders_bounded_examples():
    store = InMemoryValidatedExampleStore(max_examples=3, max_context_chars=800)
    disabled = ValidatedExampleMemory(store, enabled=False)
    example = _example()
    assert await disabled.add(example) is False
    assert await disabled.recall(
        scope_id=example.scope_id,
        schema_fingerprint=example.schema_fingerprint,
        question_pattern=example.question_pattern,
    ) == ()
    assert disabled.render_prompt([example.for_prompt()]) == ""

    enabled = ValidatedExampleMemory(store, enabled=True, max_context_chars=800)
    assert await enabled.add(example) is True
    records = await enabled.recall(
        scope_id=example.scope_id,
        schema_fingerprint=example.schema_fingerprint,
        question_pattern=example.question_pattern,
    )
    rendered = enabled.render_prompt(records)
    assert len(rendered) <= 800
    assert "VERIFIED SQL EXAMPLES" in rendered
    assert "Question pattern" in rendered


def test_schema_fingerprint_ignores_descriptions_and_is_shape_stable():
    left = [
        ["orders", "description one", None, [{"columnName": "id"}, {"columnName": "status"}]],
    ]
    right = [
        ["orders", "description changed", None, [{"columnName": "status"}, {"columnName": "id"}]],
    ]
    assert schema_fingerprint_from_tables(left) == schema_fingerprint_from_tables(right)
