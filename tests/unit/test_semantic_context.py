"""SemanticContextBuilder tests (bounded source-labelled context)."""

import pytest

from api.semantic import SemanticContextBuilder

pytestmark = pytest.mark.unit


def test_builder_labels_sources_and_keeps_priority_order():
    context = SemanticContextBuilder(512).build(
        "How many orders?",
        schema={"tables": ["orders"]},
        instructions="Use paid orders.",
        metric_context="orders_count",
        history=["previous question"],
        memory="confirmed convention",
    )
    assert context.question == "How many orders?"
    assert context.schema_text
    assert '<question source="request">' in context.rendered
    assert '<schema source="schema">' in context.rendered
    assert context.used_chars <= 512
    assert [source.kind for source in context.sources][:2] == ["question", "schema"]


def test_builder_redacts_secrets_and_omits_low_priority_content_when_needed():
    context = SemanticContextBuilder(64, max_fragment_chars=32).build(
        "question",
        schema={"password": "super-secret", "table": "orders"},
        memory="m" * 1000,
    )
    assert "super-secret" not in context.rendered
    assert "password" not in context.rendered
    assert len(context.rendered) <= 64
    assert context.omitted_sources or any(item.truncated for item in context.fragments)


def test_builder_aliases_and_input_bounds():
    builder = SemanticContextBuilder(256)
    context = builder.build_context(
        "q", schema_context="schema", user_rules_spec="rule", memory_context="memory"
    )
    assert context.schema_text == "schema"
    assert context.user_rules == "rule"
    assert context.memory == "memory"
    assert builder.render(context) == context.rendered
    with pytest.raises(ValueError):
        SemanticContextBuilder(31)
