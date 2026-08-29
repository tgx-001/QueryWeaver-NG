"""Bounded, immutable contracts for the semantic layer.

The models in this module are intentionally small enough to cross an agent or
pipeline boundary.  They contain descriptions and references, never provider
credentials or database connection strings.  ``tuple`` fields are used for
collections so ``frozen=True`` also gives callers deep immutability at the
contract boundary (Pydantic's frozen list fields would still be mutable).
"""
# Immutable Pydantic contracts intentionally repeat their local model config.
# pylint: disable=duplicate-code

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


_Text = Annotated[str, Field(max_length=512)]
_ShortText = Annotated[str, Field(max_length=256)]
_Name = Annotated[str, Field(min_length=1, max_length=128)]
_Code = Annotated[str, Field(min_length=1, max_length=96)]
_StringList = tuple[Annotated[str, Field(max_length=256)], ...]


class _ImmutableModel(BaseModel):
    """Common strict Pydantic configuration for semantic contracts."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )


class SemanticSource(_ImmutableModel):
    """A bounded, auditable origin for one semantic assertion."""

    kind: Literal[
        "question", "evidence", "schema", "relationship",
        "metric", "user_rule", "history", "memory", "semantic_catalog",
    ]
    source_id: str | None = Field(default=None, max_length=128)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class SemanticProjection(_ImmutableModel):
    """One requested output expression and its resolved SQL expression."""

    expression_kind: Literal["column", "metric", "aggregate", "derived"]
    requested_name: _Name
    resolved_expression: str | None = Field(default=None, max_length=768)
    source: SemanticSource


class SemanticPredicate(_ImmutableModel):
    """One filter/condition in the user's requested semantic intent."""

    subject: _Name
    operator: _ShortText
    value: str | int | float | bool | None = None
    value_type: str | None = Field(default=None, max_length=32)
    scope: Literal["row", "group", "window", "subquery"] = "row"
    source: SemanticSource

    @model_validator(mode="after")
    def validate_operator(self) -> "SemanticPredicate":
        if not self.operator:
            raise ValueError("predicate operator must not be empty")
        return self


class SemanticMetric(_ImmutableModel):
    """A metric request, including optional business-caliber information."""

    name: _Name
    caliber: str | None = Field(default=None, max_length=256)
    formula: str | None = Field(default=None, max_length=768)
    numerator: str | None = Field(default=None, max_length=512)
    denominator: str | None = Field(default=None, max_length=512)
    aggregation: str | None = Field(default=None, max_length=64)
    source: SemanticSource


class AnalysisSelfCheck(_ImmutableModel):
    """Short model self-check; it is evidence, never the final decision."""

    projection_covered: bool = False
    grain_matched: bool = False
    aggregation_matched: bool = False
    filters_covered: bool = False
    join_path_supported: bool = False
    order_limit_matched: bool = False


class SemanticIntent(_ImmutableModel):
    """Structured, bounded representation of what a question asks for."""

    operation: Literal["select", "insert", "update", "delete"] = "select"
    projections: tuple[SemanticProjection, ...] = Field(default=(), max_length=32)
    entity_grain: _StringList = ()
    group_by: _StringList = ()
    metrics: tuple[SemanticMetric, ...] = Field(default=(), max_length=16)
    predicates: tuple[SemanticPredicate, ...] = Field(default=(), max_length=48)
    ordering: _StringList = ()
    limit: int | None = Field(default=None, ge=0, le=100_000)
    tie_policy: Literal["single", "all", "unspecified"] = "unspecified"
    required_entities: _StringList = ()
    preferred_join_path: _StringList = ()
    ambiguity_codes: tuple[_Code, ...] = Field(default=(), max_length=16)
    missing_semantics: _StringList = ()
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

class SemanticViolation(_ImmutableModel):
    """One deterministic semantic conformance observation."""

    rule_id: _Code
    severity: Literal["info", "warning", "error"]
    intent_path: _ShortText
    sql_evidence: str | None = Field(default=None, max_length=768)
    message_for_model: _Text
    repairable: bool = False


class SemanticContextFragment(_ImmutableModel):
    """A bounded source-labelled part of a semantic prompt context."""

    source: SemanticSource
    content: str = Field(max_length=8_192)
    priority: int = Field(default=0, ge=0, le=100)
    truncated: bool = False

    @property
    def text(self) -> str:
        """Compatibility alias for callers that call fragment text content."""

        return self.content


class SemanticContext(_ImmutableModel):
    """Source-labelled, character-budgeted context passed to Analysis."""

    fragments: tuple[SemanticContextFragment, ...] = Field(default=(), max_length=64)
    rendered: str = Field(default="", max_length=32_000)
    char_budget: int = Field(default=16_000, ge=1, le=100_000)
    used_chars: int = Field(default=0, ge=0, le=32_000)
    omitted_sources: tuple[SemanticSource, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def validate_rendered_size(self) -> "SemanticContext":
        if self.used_chars != len(self.rendered):
            raise ValueError("used_chars must equal rendered character count")
        if self.used_chars > self.char_budget:
            raise ValueError("rendered context exceeds char_budget")
        return self

    @property
    def sections(self) -> tuple[SemanticContextFragment, ...]:
        """Alias used by prompt renderers that call fragments sections."""

        return self.fragments

    @property
    def char_count(self) -> int:
        """Compatibility alias for the consumed character count."""

        return self.used_chars

    @property
    def sources(self) -> tuple[SemanticSource, ...]:
        """Source metadata in rendered order."""

        return tuple(fragment.source for fragment in self.fragments)

    def source_text(self, kind: str, source_id: str | None = None) -> str:
        """Return bounded text for one source kind, without re-rendering."""

        parts = [
            fragment.content for fragment in self.fragments
            if fragment.source.kind == kind
            and (source_id is None or fragment.source.source_id == source_id)
        ]
        return "\n".join(parts)

    @property
    def question(self) -> str:
        return self.source_text("question")

    @property
    def instructions(self) -> str:
        return self.source_text("evidence", "instructions")

    @property
    def schema_text(self) -> str:
        return self.source_text("schema")

    @property
    def metric_context(self) -> str:
        return self.source_text("metric")

    @property
    def semantic_catalog(self) -> str:
        """Published semantic-catalog text, when the optional reader is on."""

        return self.source_text("semantic_catalog")

    @property
    def user_rules(self) -> str:
        return self.source_text("user_rule")

    @property
    def history(self) -> str:
        return self.source_text("history")

    @property
    def memory(self) -> str:
        return self.source_text("memory")

    def to_prompt(self) -> str:
        """Return the character-budgeted rendering."""

        return self.rendered


__all__ = [
    "AnalysisSelfCheck",
    "SemanticContext",
    "SemanticContextFragment",
    "SemanticIntent",
    "SemanticMetric",
    "SemanticPredicate",
    "SemanticProjection",
    "SemanticSource",
    "SemanticViolation",
]
