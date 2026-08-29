"""Prompt Registry and deterministic few-shot selection tests."""

import hashlib

import pytest

from api.prompts import PromptRegistry, PromptVersionError, examples_as_text, select_examples

pytestmark = pytest.mark.unit


def test_registry_versions_fail_fast_and_static_sha_is_stable():
    registry = PromptRegistry()
    template = registry.get("analysis", "v2")
    assert "{semantic_context}" in template
    assert registry.static_sha256("analysis-v2") == hashlib.sha256(
        template.encode("utf-8")
    ).hexdigest()
    with pytest.raises(PromptVersionError):
        registry.get("analysis", "v99")


def test_descriptor_excludes_dynamic_text_and_render_is_deterministic():
    registry = PromptRegistry()
    rendered, descriptor = registry.render_with_descriptor(
        "analysis-v2",
        values={"semantic_context": "secret=should-not-be-in-descriptor", "examples": "example"},
        contract_version="analysis-response-v2",
        selected_example_ids=("projection-001",),
        schema_char_count=100,
    )
    assert "secret=should-not-be-in-descriptor" in rendered
    assert descriptor.prompt_id == "analysis-v2"
    assert descriptor.prompt_sha256 == registry.static_sha256("analysis-v2")
    assert descriptor.rendered_char_count == len(rendered)
    assert descriptor.schema_char_count == 100
    assert "secret" not in descriptor.model_dump_json()


def test_example_selection_is_bounded_and_feature_sensitive():
    selected = select_examples(
        "Which customer had the highest revenue in each month?",
        max_examples=2,
        feature_selection=("extreme", "grain"),
    )
    assert len(selected) == 2
    assert {item.category for item in selected} == {"extreme", "grain"}
    assert len(examples_as_text(selected, max_chars=10_000)) <= 10_000
    with pytest.raises(ValueError):
        select_examples("q", max_examples=9)
