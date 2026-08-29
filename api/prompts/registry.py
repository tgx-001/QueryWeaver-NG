"""Versioned prompt assets and deterministic few-shot example selection.

The registry intentionally deals only with static assets.  Request data is
rendered by the caller and is never included in the static digest or persisted
by this module.
"""
# Static example records intentionally keep their complete shape on one line
# for easy copy/review in prompt snapshots.
# pylint: disable=line-too-long,too-many-arguments

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .models import PromptDescriptor, PromptExample


class PromptVersionError(ValueError):
    """Raised when a prompt id/version is not an explicitly registered asset."""


def _normalise_key(prompt_id: str, version: str | None = None) -> str:
    prompt_id = str(prompt_id or "").strip().lower()
    version = str(version or "").strip().lower()
    if version and version.startswith(prompt_id + "-"):
        return version
    if not version:
        return prompt_id
    return f"{prompt_id}-{version}"


def _term_tokens(value: Any) -> set[str]:
    return {
        token for token in re.findall(r"[a-z][a-z0-9_]{1,31}", str(value or "").lower())
        if len(token) > 1
    }


_BUILTIN_EXAMPLES: tuple[PromptExample, ...] = (
    PromptExample(
        example_id="projection-001",
        category="projection",
        trigger_terms=("list", "show", "column", "field", "only"),
        question="List the customer identifier for customers created this year.",
        guidance=(
            "Return exactly the requested identifier. Do not add a name, debug column, "
            "or SELECT * when the question asks for one field."
        ),
        schema="customers(customer_id, created_at, display_name)",
        output='{"semantic_intent":{"projections":[{"requested_name":"customer_id"}]},"sql_query":"SELECT customer_id FROM customers WHERE created_at >= :year_start"}',
    ),
    PromptExample(
        example_id="aggregation-001",
        category="aggregation",
        trigger_terms=("how", "many", "count", "distinct", "percentage", "rate", "ratio"),
        question="What percentage of paid invoices were refunded this year?",
        guidance=(
            "Keep numerator and denominator on the same population. Count the requested "
            "entity at its defining grain and use DISTINCT only when joins multiply it."
        ),
        schema="invoices(invoice_id, payment_status, refund_status, paid_at)",
        output='{"semantic_intent":{"metrics":[{"name":"refund_percentage","aggregation":"percentage","formula":"refunded paid invoices / paid invoices * 100"}]},"sql_query":"SELECT 100.0 * SUM(CASE WHEN refund_status = \'refunded\' THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) FROM invoices WHERE payment_status = \'paid\'"}',
    ),
    PromptExample(
        example_id="grain-001",
        category="grain",
        trigger_terms=("month", "monthly", "year", "annual", "per", "group"),
        question="Show revenue per month.",
        guidance=(
            "Extract the requested grain first, group by that expression, and only then "
            "apply a threshold or ranking at the same grain."
        ),
        schema="orders(order_id, ordered_at, amount)",
        output='{"semantic_intent":{"group_by":["month(ordered_at)"]},"sql_query":"SELECT DATE_TRUNC(\'month\', ordered_at), SUM(amount) FROM orders GROUP BY DATE_TRUNC(\'month\', ordered_at)"}',
    ),
    PromptExample(
        example_id="join-path-001",
        category="join_path",
        trigger_terms=("join", "customer", "order", "account", "related"),
        question="Count customers with a paid order.",
        guidance=(
            "Use the shortest relationship-supported join and preserve the customer grain; "
            "do not introduce unrelated bridge tables."
        ),
        schema="customers(customer_id) -> orders(order_id, customer_id, status)",
        output='{"semantic_intent":{"required_entities":["customers","orders"],"preferred_join_path":["customers -> orders"]},"sql_query":"SELECT COUNT(DISTINCT c.customer_id) FROM customers c JOIN orders o ON o.customer_id = c.customer_id WHERE o.status = \'paid\'"}',
    ),
    PromptExample(
        example_id="boolean-scope-001",
        category="boolean_scope",
        trigger_terms=("or", "and", "either", "both", "condition"),
        question="Find active customers in either region A or region B who joined this year.",
        guidance=(
            "Parenthesize the OR branch before applying the AND time predicate so the time "
            "scope covers both alternatives."
        ),
        schema="customers(customer_id, region, status, joined_at)",
        output='{"semantic_intent":{"predicates":[{"subject":"region","operator":"IN"},{"subject":"joined_at","operator":">="}]},"sql_query":"SELECT customer_id FROM customers WHERE status = \'active\' AND region IN (\'A\', \'B\') AND joined_at >= :year_start"}',
    ),
    PromptExample(
        example_id="time-scope-001",
        category="time_scope",
        trigger_terms=("year", "date", "during", "last", "period", "before", "after"),
        question="Compare paid orders in the requested reporting period.",
        guidance=(
            "Apply the reporting-period predicate at every query layer whose rows contribute "
            "to the metric; do not filter only the outer result when a subquery defines a population."
        ),
        schema="orders(order_id, paid_at, customer_id)",
        output='{"semantic_intent":{"predicates":[{"subject":"paid_at","operator":"BETWEEN","scope":"subquery","value_type":"date"}]},"sql_query":"SELECT ... FROM (SELECT ... FROM orders WHERE paid_at BETWEEN :start_date AND :end_date) paid_orders"}',
    ),
    PromptExample(
        example_id="extreme-001",
        category="extreme",
        trigger_terms=("highest", "lowest", "top", "bottom", "most", "least", "maximum", "minimum"),
        question="Which product has the highest revenue?",
        guidance=(
            "If the question asks for the entity, return the entity and use ORDER BY metric "
            "DESC LIMIT 1. If it asks only for the numeric value, use the appropriate aggregate."
        ),
        schema="products(product_id, name); order_lines(product_id, revenue)",
        output='{"semantic_intent":{"ordering":["revenue DESC"],"limit":1},"sql_query":"SELECT product_id FROM order_lines GROUP BY product_id ORDER BY SUM(revenue) DESC LIMIT 1"}',
    ),
    PromptExample(
        example_id="ambiguity-001",
        category="ambiguity",
        trigger_terms=("which", "meaning", "definition", "ambiguous", "rate", "active"),
        question="Show the active rate when two published definitions exist and none is selected.",
        guidance=(
            "Do not guess between competing business calibers. Return the confirmed partial "
            "intent and request the missing caliber; do not emit guessed SQL."
        ),
        schema="events(event_id, status, occurred_at)",
        output='{"is_sql_translatable":false,"semantic_intent":{"ambiguity_codes":["metric_caliber_missing"],"confidence":0.0},"sql_query":""}',
    ),
)


class PromptRegistry:
    """Registry for static prompt templates with fail-fast version lookup."""

    _DEFAULT_ASSETS = {
        "analysis-v1": "analysis/v1.md",
        "analysis-v2": "analysis/v2.md",
        "relevancy-v2": "relevancy/v2.md",
        "semantic-repair-v1": "semantic_repair/v1.md",
        "healer-v2": "healer/v2.md",
        "response-v2": "response/v2.md",
    }

    def __init__(self, root: str | Path | None = None, *, assets: Mapping[str, str] | None = None):
        self.root = Path(root) if root is not None else Path(__file__).parent
        self._assets = dict(assets or self._DEFAULT_ASSETS)
        if not self._assets:
            raise PromptVersionError("prompt registry cannot be empty")

    @property
    def versions(self) -> tuple[str, ...]:
        return tuple(sorted(self._assets))

    def _resolve(self, prompt_id: str, version: str | None = None) -> tuple[str, Path]:
        key = _normalise_key(prompt_id, version)
        if key not in self._assets:
            available = ", ".join(self.versions)
            raise PromptVersionError(
                f"Unknown prompt version '{key}'. Registered versions: {available}"
            )
        path = self.root / self._assets[key]
        if not path.is_file():
            raise PromptVersionError(f"Prompt asset for '{key}' is missing: {path}")
        return key, path

    def get(self, prompt_id: str, version: str | None = None) -> str:
        """Load a registered template, raising instead of silently falling back."""

        if isinstance(version, Mapping):
            raise TypeError("prompt version must be a string; pass values to render")
        _key, path = self._resolve(prompt_id, version)
        return path.read_text(encoding="utf-8")

    get_template = get
    get_prompt = get

    def static_sha256(self, prompt_id: str, version: str | None = None) -> str:
        """Digest only the static UTF-8 asset bytes."""

        return hashlib.sha256(self.get(prompt_id, version).encode("utf-8")).hexdigest()

    get_static_sha256 = static_sha256

    def describe(
        self,
        prompt_id: str,
        version: str | None = None,
        *,
        contract_version: str = "unspecified",
        example_set_version: str = "generic-v1",
        selected_example_ids: Iterable[str] = (),
        rendered_char_count: int = 0,
        schema_char_count: int = 0,
    ) -> PromptDescriptor:
        key, _path = self._resolve(prompt_id, version)
        example_ids = tuple(selected_example_ids)
        return PromptDescriptor(
            # Store the canonical id/version pair (for example
            # ``analysis-v2``), even when callers used the shorthand
            # ``describe("analysis", "v2")``.
            prompt_id=key,
            prompt_version=key,
            prompt_sha256=self.static_sha256(prompt_id, version),
            contract_version=contract_version,
            example_set_version=example_set_version,
            selected_example_ids=example_ids,
            rendered_char_count=rendered_char_count,
            schema_char_count=schema_char_count,
        )

    descriptor = describe

    get_descriptor = describe

    def select_examples(
        self,
        question: str,
        *,
        max_examples: int = 3,
        example_set_version: str = "generic-v1",
        feature_selection: Iterable[str] = (),
    ) -> tuple[PromptExample, ...]:
        """Select examples through the registry's versioned catalog."""

        return select_examples(
            question,
            max_examples=max_examples,
            examples=self.load_examples(example_set_version),
            feature_selection=feature_selection,
        )

    def render(
        self,
        prompt_id: str,
        version: str | None = None,
        *,
        values: Mapping[str, Any] | None = None,
        contract_version: str = "unspecified",
        example_set_version: str = "generic-v1",
        selected_example_ids: Iterable[str] = (),
        schema_char_count: int = 0,
    ) -> str:
        """Render a template without affecting its static digest.

        ``str.format`` is deliberately not used: dynamic schema text often
        contains braces from JSON examples.  Only explicitly supplied token
        placeholders are replaced.
        """

        # Accept ``render("analysis-v2", values)`` as a convenience while
        # keeping the explicit keyword form preferred and unambiguous.
        if isinstance(version, Mapping) and values is None:
            values = version
            version = None
        template = self.get(prompt_id, version)
        example_ids = tuple(selected_example_ids)
        rendered = template
        for key, value in (values or {}).items():
            rendered = rendered.replace("{" + str(key) + "}", str(value))
        # Validate the version and descriptor even though only the rendered
        # string is returned.  Callers that need metadata should use
        # ``render_with_descriptor``.
        self.describe(
            prompt_id, version,
            contract_version=contract_version,
            example_set_version=example_set_version,
            selected_example_ids=example_ids,
            rendered_char_count=len(rendered),
            schema_char_count=schema_char_count,
        )
        return rendered

    def render_with_descriptor(
        self,
        prompt_id: str,
        version: str | None = None,
        *,
        values: Mapping[str, Any] | None = None,
        contract_version: str = "unspecified",
        example_set_version: str = "generic-v1",
        selected_example_ids: Iterable[str] = (),
        schema_char_count: int = 0,
    ) -> tuple[str, PromptDescriptor]:
        example_ids = tuple(selected_example_ids)
        rendered = self.render(
            prompt_id, version,
            values=values,
            contract_version=contract_version,
            example_set_version=example_set_version,
            selected_example_ids=example_ids,
            schema_char_count=schema_char_count,
        )
        return rendered, self.describe(
            prompt_id, version,
            contract_version=contract_version,
            example_set_version=example_set_version,
            selected_example_ids=example_ids,
            rendered_char_count=len(rendered),
            schema_char_count=schema_char_count,
        )

    render_prompt = render

    def load_examples(self, example_set_version: str = "generic-v1") -> tuple[PromptExample, ...]:
        """Load generic examples; unknown sets fail fast like prompt versions."""

        if example_set_version not in {"generic-v1", "bird-error-patterns-v1"}:
            raise PromptVersionError(f"Unknown example set version '{example_set_version}'")
        return _BUILTIN_EXAMPLES


def select_examples(
    question: str,
    *,
    max_examples: int = 3,
    examples: Sequence[PromptExample] | None = None,
    feature_selection: Iterable[str] = (),
) -> tuple[PromptExample, ...]:
    """Select at most ``max_examples`` examples deterministically.

    Scores are based only on lexical features supplied by the request; no LLM
    call is made.  Ties are resolved by category and id for reproducible
    prompt snapshots.
    """

    if max_examples < 0 or max_examples > 8:
        raise ValueError("max_examples must be between 0 and 8")
    if max_examples == 0:
        return ()
    candidates = tuple(examples or _BUILTIN_EXAMPLES)
    query_tokens = _term_tokens(question)
    selected_features = _term_tokens(" ".join(feature_selection))
    scored: list[tuple[int, str, str, PromptExample]] = []
    for example in candidates:
        triggers = _term_tokens(example.trigger_terms)
        category_tokens = _term_tokens(example.category)
        score = 2 * len(query_tokens.intersection(triggers))
        score += len(query_tokens.intersection(category_tokens))
        score += 4 if example.category in selected_features else 0
        scored.append((score, example.category, example.example_id, example))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    # Keep a useful shape example even for a query with no recognized feature.
    return tuple(item[3] for item in scored[:max_examples])


def examples_as_text(examples: Sequence[PromptExample], *, max_chars: int = 12_000) -> str:
    """Serialize selected examples with a hard character bound."""

    if max_chars < 0:
        raise ValueError("max_chars must be non-negative")
    chunks: list[str] = []
    for example in examples:
        chunk = (
            f"Example {example.example_id} ({example.category})\n"
            f"Question: {example.question}\nSchema: {example.schema_text}\n"
            f"Guidance: {example.guidance}\nOutput shape: {example.output}"
        )
        candidate = "\n\n".join(chunks + [chunk])
        if len(candidate) > max_chars:
            break
        chunks.append(chunk)
    return "\n\n".join(chunks)


__all__ = [
    "PromptRegistry",
    "PromptVersionError",
    "examples_as_text",
    "select_examples",
]
