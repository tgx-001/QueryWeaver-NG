"""Pydantic contracts for prompt assets (never for rendered user data)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PromptExample(BaseModel):
    """A generic, fictional-schema few-shot example."""

    example_id: str = Field(min_length=1, max_length=128)
    category: str = Field(min_length=1, max_length=64)
    trigger_terms: tuple[str, ...] = Field(default=(), max_length=16)
    question: str = Field(max_length=512)
    guidance: str = Field(max_length=768)
    schema_text: str = Field(max_length=1_024, alias="schema")
    output: str = Field(max_length=4_096)

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        str_strip_whitespace=True,
        populate_by_name=True,
    )


class PromptDescriptor(BaseModel):
    """Stable, non-sensitive metadata for one rendered prompt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_id: str = Field(min_length=1, max_length=128)
    prompt_version: str = Field(min_length=1, max_length=64)
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    contract_version: str = Field(min_length=1, max_length=128)
    example_set_version: str = Field(min_length=1, max_length=64)
    selected_example_ids: tuple[str, ...] = Field(default=(), max_length=8)
    rendered_char_count: int = Field(default=0, ge=0, le=100_000)
    schema_char_count: int = Field(default=0, ge=0, le=100_000)

    @property
    def static_sha256(self) -> str:
        """Alias used by trace adapters that call the field static digest."""

        return self.prompt_sha256

    def to_dict(self) -> dict:
        return self.model_dump()
