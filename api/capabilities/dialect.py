"""Dialect capability adapters that delegate SQL behavior to existing helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

import sqlglot
from api.core.pipeline import (
    auto_quote_sql_identifiers,
    check_schema_modification,
    detect_destructive_operation,
)
from api.sql_utils import DatabaseSpecificQuoter


class DialectError(ValueError):
    """Stable, SQL-free dialect capability error."""

    def __init__(self, code: str, public_message: str, *, cause: Optional[BaseException] = None):
        self.code = code
        self.public_message = public_message[:256]
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return f"DialectError(code={self.code!r}, public_message={self.public_message!r})"

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "public_message": self.public_message}


_DIALECT_ALIASES = {
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "mysql": "mysql",
    "snowflake": "snowflake",
}
_SQLGLOT_DIALECTS = {
    "postgresql": "postgres",
    "mysql": "mysql",
    "snowflake": "snowflake",
}


@dataclass(frozen=True, slots=True)
class DialectAdapter:
    """Canonical database type plus the SQL parser/quoting conventions."""

    database_type: str
    sqlglot_dialect: str
    quote_char: str

    def parse_single(self, sql: str) -> Any:
        """Parse exactly one statement, failing closed on every parse issue."""

        if not isinstance(sql, str) or not sql.strip():
            raise DialectError("invalid_sql", "SQL must not be empty")
        try:
            statements = [
                statement for statement in sqlglot.parse(sql, read=self.sqlglot_dialect)
                if statement is not None
            ]
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise DialectError("sql_parse_failed", "SQL parsing failed", cause=exc) from None
        if len(statements) != 1:
            code = "multiple_sql_statements" if len(statements) > 1 else "sql_parse_failed"
            raise DialectError(code, "Exactly one SQL statement is required")
        return statements[0]

    def classify_destructive(self, sql: str) -> tuple[str, bool]:
        """Reuse the existing fail-closed destructive SQL classifier."""

        try:
            self.parse_single(sql)
        except DialectError:
            return "UNKNOWN", True
        return detect_destructive_operation(sql, self.database_type)

    def auto_quote(self, sql: str, known_tables: set[str]) -> tuple[str, bool]:
        """Delegate identifier quoting to the established SQL utility."""

        return auto_quote_sql_identifiers(sql, known_tables, self.database_type)

    def schema_modification(self, sql: str, loader_class: Any) -> tuple[bool, str]:
        """Delegate schema modification classification to the loader adapter."""

        if loader_class is None or not hasattr(loader_class, "is_schema_modifying_query"):
            raise DialectError("loader_unavailable", "Schema loader capability is unavailable")
        try:
            return check_schema_modification(sql, loader_class)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise DialectError("schema_classification_failed", "Schema classification failed", cause=exc) from None


class DialectRegistry:
    """Registry restricted to the supported PostgreSQL/MySQL/Snowflake set."""

    def __init__(self, adapters: Optional[Mapping[str, DialectAdapter]] = None):
        if adapters is None:
            adapters = {
                name: DialectAdapter(
                    database_type=name,
                    sqlglot_dialect=_SQLGLOT_DIALECTS[name],
                    quote_char=DatabaseSpecificQuoter.get_quote_char(name),
                )
                for name in ("postgresql", "mysql", "snowflake")
            }
        self._adapters = dict(adapters)

    def get(self, database_type: str) -> DialectAdapter:
        canonical = _DIALECT_ALIASES.get(str(database_type or "").strip().lower())
        if canonical is None or canonical not in self._adapters:
            raise DialectError("unsupported_dialect", "Unsupported database dialect")
        return self._adapters[canonical]

    def __contains__(self, database_type: str) -> bool:
        try:
            self.get(database_type)
            return True
        except DialectError:
            return False

    def supported(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))


__all__ = ["DialectAdapter", "DialectError", "DialectRegistry"]
