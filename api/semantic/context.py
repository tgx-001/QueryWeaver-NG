"""Build a bounded, source-labelled semantic context for Analysis prompts."""
# The builder mirrors the seven documented request sources; the argument count
# is part of its stable adapter API.
# pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from .catalog import CatalogEntryType, format_catalog_entry
from .models import (
    SemanticContext,
    SemanticContextFragment,
    SemanticSource,
)


_SECRET_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|password|passwd|secret|token|credential|authorization|"
    r"access[_-]?key|private[_-]?key|dsn|connection[_-]?string)"
)
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:api[_-]?key|password|passwd|secret|token|authorization|"
    r"credential)\b\s*[=:]\s*)([^\s,;]+)"
)
_URL_RE = re.compile(r"(?i)\b(?:https?|postgres(?:ql)?|mysql|mssql)://[^\s'\";,)]*")


def _redact_value(value: Any, *, depth: int = 0) -> Any:
    """Recursively remove credential-shaped mapping values before serialization."""

    if depth >= 6:
        return "[redacted-depth]"
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:256]:
            key_text = str(key)
            result[key_text] = (
                "[redacted]" if _SECRET_KEY_RE.search(key_text)
                else _redact_value(item, depth=depth + 1)
            )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        # Sets have no stable iteration order; sorting their textual form
        # keeps prompt snapshots reproducible without changing normal lists.
        if isinstance(value, (set, frozenset)):
            items.sort(key=str)
        return [_redact_value(item, depth=depth + 1) for item in items[:256]]
    return value


def _redact_text(value: Any, limit: int) -> str:
    """Serialize one source without retaining common credential forms."""

    if value is None:
        return ""
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    elif hasattr(value, "dict") and callable(value.dict):
        value = value.dict()
    value = _redact_value(value)
    if isinstance(value, (Mapping, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    else:
        text = str(value)
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1[redacted]", text)
    text = _URL_RE.sub("[redacted-url]", text)
    return text[:limit]


class SemanticContextBuilder:
    """Merge request sources in a deterministic order under a char budget.

    ``build`` accepts both the names used by the legacy Analysis agent
    (``metric_context``, ``memory_context``) and the concise names used by
    Pipeline V2.  It returns a Pydantic contract rather than a mutable dict.
    Dynamic values are treated as data and are never allowed to provide prompt
    instructions outside their labelled block.
    """

    DEFAULT_BUDGET = 16_000
    MAX_BUDGET = 32_000
    MAX_FRAGMENT_CHARS = 8_192

    # Lower number means higher retention priority when the budget is tight.
    _PRIORITY = {
        "question": 0,
        "schema": 1,
        "evidence": 2,
        "semantic_catalog": 3,
        "metric": 4,
        "user_rule": 5,
        "history": 6,
        "memory": 7,
    }

    def __init__(
        self,
        max_chars: int = DEFAULT_BUDGET,
        *,
        max_fragment_chars: int = MAX_FRAGMENT_CHARS,
        catalog_reader: Any = None,
        catalog_store: Any = None,
        catalog_enabled: bool = False,
        catalog_top_k: int = 8,
    ):
        max_chars = int(max_chars)
        max_fragment_chars = int(max_fragment_chars)
        if max_chars < 32 or max_chars > self.MAX_BUDGET:
            raise ValueError(f"max_chars must be between 32 and {self.MAX_BUDGET}")
        if max_fragment_chars < 16 or max_fragment_chars > self.MAX_FRAGMENT_CHARS:
            raise ValueError(
                f"max_fragment_chars must be between 16 and {self.MAX_FRAGMENT_CHARS}"
            )
        self.max_chars = max_chars
        self.max_fragment_chars = max_fragment_chars
        if catalog_top_k < 1 or catalog_top_k > 64:
            raise ValueError("catalog_top_k must be between 1 and 64")
        # ``catalog_store`` is an intentionally explicit alias for callers
        # migrating from the metrics storage terminology.  A reader is never
        # created implicitly, so the default builder remains zero-cost.
        self.catalog_reader = catalog_reader or catalog_store
        self.catalog_enabled = bool(catalog_enabled)
        self.catalog_top_k = int(catalog_top_k)

    def _read_published_catalog(
        self,
        query: str,
        *,
        graph_id: str | None,
        schema_fingerprint: str | None,
        published_catalog: Any = None,
    ) -> tuple[CatalogEntryType, ...]:
        """Read fresh published entries through an injected reader only.

        The Builder is synchronous, just like the existing prompt renderer.
        Async external adapters should expose a request-local synchronous cache
        or be consumed by a preceding pipeline stage; an awaitable is ignored
        rather than accidentally rendering a coroutine object into a prompt.
        """

        candidates: Any = published_catalog
        reader = self.catalog_reader
        if candidates is None and self.catalog_enabled and reader is not None:
            try:
                search: Any = getattr(reader, "search_published", None)
                if callable(search) and graph_id and schema_fingerprint:
                    candidates = search(  # pylint: disable=not-callable
                        query,
                        graph_id=graph_id,
                        schema_fingerprint=schema_fingerprint,
                        limit=self.catalog_top_k,
                    )
                else:
                    read: Any = (
                        getattr(reader, "get_published", None)
                        or getattr(reader, "read_published", None)
                    )
                    if callable(read) and graph_id and schema_fingerprint:
                        candidates = read(graph_id, schema_fingerprint)  # pylint: disable=not-callable
            except Exception:  # pylint: disable=broad-exception-caught
                # Catalog is an optional knowledge source.  A provider outage
                # must not make the legacy/context-only path fail.
                return ()
        if candidates is None or hasattr(candidates, "__await__"):
            return ()
        result: list[CatalogEntryType] = []
        for item in list(candidates)[: self.catalog_top_k]:
            if not getattr(item, "status", None) == "published":
                continue
            if bool(getattr(item, "stale", False)) or bool(getattr(item, "is_stale", False)):
                continue
            if graph_id and getattr(item, "graph_id", graph_id) not in {"", graph_id}:
                continue
            if schema_fingerprint and getattr(item, "schema_fingerprint", "") != schema_fingerprint:
                continue
            if isinstance(item, tuple(CatalogEntryType.__args__)):
                result.append(item)
        return tuple(result)

    def build(
        self,
        question: Any = None,
        instructions: Any = None,
        schema: Any = None,
        metric: Any = None,
        metric_context: Any = None,
        user_rules: Any = None,
        history: Any = None,
        memory: Any = None,
        *,
        schema_context: Any = None,
        evidence: Any = None,
        user_rules_spec: Any = None,
        memory_context: Any = None,
        graph_id: str | None = None,
        schema_fingerprint: str | None = None,
        catalog_query: Any = None,
        published_catalog: Any = None,
    ) -> SemanticContext:
        """Build context from query, schema and optional semantic sources."""

        catalog_items = self._read_published_catalog(
            str(catalog_query if catalog_query is not None else question or ""),
            graph_id=graph_id,
            schema_fingerprint=schema_fingerprint,
            published_catalog=published_catalog if self.catalog_enabled else None,
        ) if self.catalog_enabled else ()
        catalog_text = "\n".join(format_catalog_entry(item) for item in catalog_items)

        values = [
            ("question", "request", question),
            ("schema", "schema", schema if schema is not None else schema_context),
            # ``instructions`` and explicit evidence are one trust boundary,
            # but retaining both blocks makes their provenance auditable.
            ("evidence", "instructions", instructions),
            ("evidence", "request-evidence", evidence),
            ("semantic_catalog", "published", catalog_text),
            ("metric", "metric", metric),
            ("metric", "published", metric_context),
            (
                "user_rule", "user_rules",
                user_rules,
            ),
            ("user_rule", "user-rules-spec", user_rules_spec),
            ("history", "history", history),
            ("memory", "memory", memory),
            ("memory", "request-memory", memory_context),
        ]
        fragments: list[SemanticContextFragment] = []
        for kind, source_id, value in values:
            if value is None:
                continue
            content = _redact_text(value, self.max_fragment_chars)
            if not content.strip():
                continue
            source = SemanticSource(
                kind=kind, source_id=source_id, confidence=1.0 if kind in {"question", "schema"} else 0.8,
            )
            fragments.append(SemanticContextFragment(
                source=source,
                content=content,
                priority=self._PRIORITY[kind],
                truncated=len(_redact_text(value, self.max_fragment_chars + 1)) > self.max_fragment_chars,
            ))

        # Stable source ordering is important for prompt snapshots.  The
        # priority also determines which sources survive a small budget.
        fragments.sort(key=lambda item: (item.priority, item.source.kind, item.source.source_id or ""))
        kept: list[SemanticContextFragment] = []
        omitted: list[SemanticSource] = []
        rendered_parts: list[str] = []
        used = 0
        for fragment in fragments:
            label = f'<{fragment.source.kind} source="{fragment.source.source_id or "request"}">\n'
            closing = f"\n</{fragment.source.kind}>"
            available = self.max_chars - used
            full = label + fragment.content + closing
            if available <= 0:
                omitted.append(fragment.source)
                continue
            if len(full) > available:
                # Preserve the source boundary and leave the context valid.
                min_overhead = len(label) + len(closing)
                content_limit = available - min_overhead
                if content_limit < 1:
                    omitted.append(fragment.source)
                    continue
                shortened = fragment.content[:content_limit]
                full = label + shortened + closing
                fragment = fragment.model_copy(update={"content": shortened, "truncated": True})
            kept.append(fragment)
            rendered_parts.append(full)
            used += len(full)

        rendered = "\n".join(rendered_parts)
        # Joining separators were not included in the running budget above.
        # Drop the lowest-priority tail if necessary; this branch only occurs
        # when multiple blocks are retained.
        while len(rendered) > self.max_chars and kept:
            removed = kept.pop()
            omitted.append(removed.source)
            rendered_parts.pop()
            rendered = "\n".join(rendered_parts)
        return SemanticContext(
            fragments=tuple(kept),
            rendered=rendered,
            char_budget=self.max_chars,
            used_chars=len(rendered),
            omitted_sources=tuple(omitted),
        )

    # Explicit aliases make the object convenient at service boundaries and
    # avoid callers depending on one particular naming convention.
    build_context = build
    create = build

    @staticmethod
    def render(context: SemanticContext) -> str:
        """Return only the bounded prompt representation of a context."""

        if not isinstance(context, SemanticContext):
            raise TypeError("context must be a SemanticContext")
        return context.rendered


__all__ = ["SemanticContextBuilder"]
