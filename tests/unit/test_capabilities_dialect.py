"""Dialect capability contract tests for all supported dialects."""

import pytest

from api.capabilities import DialectError, DialectRegistry


class SchemaLoader:
    @staticmethod
    def is_schema_modifying_query(sql):
        return sql.strip().upper().startswith("ALTER"), "ALTER" if sql.strip().upper().startswith("ALTER") else ""


@pytest.mark.parametrize("dialect,quote", [("postgresql", '"'), ("postgres", '"'), ("mysql", "`"), ("snowflake", '"')])
def test_registry_normalizes_supported_dialects_and_quote_chars(dialect, quote):
    adapter = DialectRegistry().get(dialect)
    assert adapter.quote_char == quote
    assert adapter.parse_single("SELECT 1") is not None


def test_registry_rejects_unknown_dialect_with_stable_error():
    with pytest.raises(DialectError) as exc_info:
        DialectRegistry().get("oracle")
    assert exc_info.value.code == "unsupported_dialect"
    assert "oracle" not in str(exc_info.value)


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
def test_parse_single_is_fail_closed_for_invalid_and_multiple_sql(dialect):
    adapter = DialectRegistry().get(dialect)
    with pytest.raises(DialectError) as invalid:
        adapter.parse_single("not valid sql !!!")
    assert invalid.value.code == "sql_parse_failed"
    with pytest.raises(DialectError) as multiple:
        adapter.parse_single("SELECT 1; SELECT 2")
    assert multiple.value.code == "multiple_sql_statements"


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
def test_classification_reuses_fail_closed_destructive_detector(dialect):
    adapter = DialectRegistry().get(dialect)
    assert adapter.classify_destructive("SELECT 1")[1] is False
    assert adapter.classify_destructive("DELETE FROM users")[1] is True
    assert adapter.classify_destructive("SELECT 1; SELECT 2")[1] is True
    assert adapter.classify_destructive("not valid sql !!!")[1] is True


def test_auto_quote_and_schema_modification_delegate_existing_helpers():
    adapter = DialectRegistry().get("postgresql")
    quoted, modified = adapter.auto_quote("SELECT * FROM order-items", {"order-items"})
    assert modified
    assert '"order-items"' in quoted
    assert adapter.schema_modification("ALTER TABLE users ADD x INT", SchemaLoader) == (True, "ALTER")


def test_mysql_quotes_known_match_table_but_not_sql_syntax_keywords():
    adapter = DialectRegistry().get("mysql")
    quoted, modified = adapter.auto_quote(
        "SELECT id FROM match m JOIN league l ON m.id = l.id",
        {"match", "league"},
    )
    assert modified is True
    assert "FROM `match`" in quoted
    assert "SELECT" in quoted and "JOIN" in quoted
    assert "`SELECT`" not in quoted
    assert "`JOIN`" not in quoted


def test_mysql_reserved_word_is_only_quoted_when_known_schema_table():
    adapter = DialectRegistry().get("mysql")
    untouched, modified = adapter.auto_quote(
        "SELECT id FROM match", {"orders"},
    )
    assert untouched == "SELECT id FROM match"
    assert modified is False
