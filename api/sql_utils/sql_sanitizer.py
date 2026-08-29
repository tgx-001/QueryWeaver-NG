"""用于处理含特殊字符标识符的 SQL 净化工具。"""

import re
from typing import Set, Tuple


class SQLIdentifierQuoter:
    """
    用于自动给包含连字符等特殊字符的 SQL 标识符（表名/列名）加引号的工具类。
    """

    # 需要加引号的字符
    SPECIAL_CHARS = {'-', ' ', '.', '@', '#', '$', '%', '^', '&', '*', '(',
                     ')', '+', '=', '[', ']', '{', '}', '|', '\\', ':',
                     ';', '"', "'", '<', '>', ',', '?', '/'}
    # 不应加引号的 SQL 关键字
    SQL_KEYWORDS = {
        'SELECT', 'FROM', 'WHERE', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'OUTER', 'ON',
        'AS', 'AND', 'OR', 'NOT', 'IN', 'BETWEEN', 'LIKE', 'IS', 'NULL', 'ORDER',
        'BY', 'GROUP', 'HAVING', 'LIMIT', 'OFFSET', 'INSERT', 'UPDATE', 'DELETE',
        'CREATE', 'DROP', 'ALTER', 'TABLE', 'INTO', 'VALUES', 'SET', 'COUNT',
        'SUM', 'AVG', 'MAX', 'MIN', 'DISTINCT', 'ALL', 'UNION', 'INTERSECT',
        'EXCEPT', 'CASE', 'WHEN', 'THEN', 'ELSE', 'END', 'CAST', 'ASC', 'DESC'
    }

    # Dialect words that may legally be schema identifiers but are parsed as
    # reserved words by the target engine.  Keep this separate from
    # ``SQL_KEYWORDS``: the latter protects grammar tokens such as SELECT/FROM
    # from being quoted by the heuristic scanner.  MATCH is the BIRD table
    # that exposed the MySQL-specific failure in production.
    DIALECT_RESERVED_IDENTIFIERS = {
        "mysql": frozenset({
            "ACCESSIBLE", "ADD", "ALL", "ALTER", "ANALYZE", "AND", "AS",
            "ASC", "ASENSITIVE", "BEFORE", "BETWEEN", "BIGINT", "BINARY",
            "BLOB", "BOTH", "BY", "CALL", "CASCADE", "CASE", "CHANGE",
            "CHAR", "CHARACTER", "CHECK", "COLLATE", "COLUMN", "CONDITION",
            "CONNECTION", "CONSTRAINT", "CONTINUE", "CONVERT", "CREATE",
            "CROSS", "CURRENT_DATE", "CURRENT_TIME", "CURRENT_TIMESTAMP",
            "CURRENT_USER", "CURSOR", "DATABASE", "DATABASES", "DAY_HOUR",
            "DAY_MICROSECOND", "DAY_MINUTE", "DAY_SECOND", "DEC", "DECIMAL",
            "DECLARE", "DEFAULT", "DELAYED", "DELETE", "DESC", "DESCRIBE",
            "DETERMINISTIC", "DISTINCT", "DISTINCTROW", "DIV", "DOUBLE",
            "DROP", "DUAL", "EACH", "ELSE", "ELSEIF", "ENCLOSED", "ESCAPED",
            "EXISTS", "EXIT", "EXPLAIN", "FALSE", "FETCH", "FLOAT", "FLOAT4",
            "FLOAT8", "FOR", "FORCE", "FOREIGN", "FROM", "FULLTEXT", "GRANT",
            "GROUP", "HAVING", "HIGH_PRIORITY", "HOUR_MICROSECOND", "HOUR_MINUTE",
            "HOUR_SECOND", "IF", "IGNORE", "IN", "INDEX", "INFILE", "INNER",
            "INOUT", "INSENSITIVE", "INSERT", "INT", "INT1", "INT2", "INT3",
            "INT4", "INT8", "INTEGER", "INTERVAL", "INTO", "IS", "ITERATE",
            "JOIN", "KEY", "KEYS", "KILL", "LEADING", "LEAVE", "LEFT", "LIKE",
            "LIMIT", "LINEAR", "LINES", "LOAD", "LOCALTIME", "LOCALTIMESTAMP",
            "LOCK", "LONG", "LONGBLOB", "LONGTEXT", "LOOP", "LOW_PRIORITY",
            "MASTER_SSL_VERIFY_SERVER_CERT", "MATCH", "MAXVALUE", "MEDIUMBLOB",
            "MEDIUMINT", "MEDIUMTEXT", "MIDDLEINT", "MINUTE_MICROSECOND", "MOD",
            "MODIFIES", "NATURAL", "NOT", "NO_WRITE_TO_BINLOG", "NULL", "NUMERIC",
            "ON", "OPTIMIZE", "OPTION", "OPTIONALLY", "OR", "ORDER", "OUT",
            "OUTER", "OUTFILE", "PRECISION", "PRIMARY", "PROCEDURE", "PURGE",
            "RANGE", "READ", "READS", "READ_WRITE", "REAL", "REFERENCES", "REGEXP",
            "RELEASE", "RENAME", "REPEAT", "REPLACE", "REQUIRE", "RESTRICT",
            "RETURN", "REVOKE", "RIGHT", "RLIKE", "SCHEMA", "SCHEMAS", "SECOND_MICROSECOND",
            "SELECT", "SENSITIVE", "SEPARATOR", "SET", "SHOW", "SMALLINT", "SPATIAL",
            "SPECIFIC", "SQL", "SQLEXCEPTION", "SQLSTATE", "SQLWARNING", "SQL_BIG_RESULT",
            "SQL_CALC_FOUND_ROWS", "SQL_SMALL_RESULT", "SSL", "STARTING", "STRAIGHT_JOIN",
            "TABLE", "TERMINATED", "THEN", "TINYBLOB", "TINYINT", "TINYTEXT", "TO",
            "TRAILING", "TRIGGER", "TRUE", "UNDO", "UNION", "UNIQUE", "UNLOCK",
            "UNSIGNED", "UPDATE", "USAGE", "USE", "USING", "UTC_DATE", "UTC_TIME",
            "UTC_TIMESTAMP", "VALUES", "VARBINARY", "VARCHAR", "VARCHARACTER", "VARYING",
            "WHEN", "WHERE", "WHILE", "WITH", "WRITE", "XOR", "YEAR_MONTH", "ZEROFILL",
        }),
        "mariadb": frozenset({"MATCH"}),
    }

    @classmethod
    def reserved_identifiers(cls, db_type: str | None = None) -> set[str]:
        """Return dialect reserved words requiring identifier quoting."""

        normalized = str(db_type or "").strip().lower()
        return set(cls.DIALECT_RESERVED_IDENTIFIERS.get(normalized, ()))

    @classmethod
    def needs_quoting(cls, identifier: str) -> bool:
        """
        根据特殊字符判断标识符是否需要加引号。

        参数:
            identifier: 要检查的表名或列名

        返回:
            若标识符需要加引号则返回 True，否则返回 False
        """
        # 已经加过引号
        if (identifier.startswith('"') and identifier.endswith('"')) or \
           (identifier.startswith('`') and identifier.endswith('`')):
            return False

        # 检查是否为 SQL 关键字
        if identifier.upper() in cls.SQL_KEYWORDS:
            return False

        # 检查是否含特殊字符
        return any(char in cls.SPECIAL_CHARS for char in identifier)

    @staticmethod
    def quote_identifier(identifier: str, quote_char: str = '"') -> str:
        """
        若标识符尚未加引号，则为其加引号。

        参数:
            identifier: 要加引号的标识符
            quote_char: 要使用的引号字符（默认值：" 用于 PostgreSQL/标准 SQL）

        返回:
            已加引号的标识符
        """
        identifier = identifier.strip()

        # 不重复加引号
        if (identifier.startswith('"') and identifier.endswith('"')) or \
           (identifier.startswith('`') and identifier.endswith('`')):
            return identifier

        return f'{quote_char}{identifier}{quote_char}'

    @classmethod
    def extract_table_names_from_query(cls, sql_query: str) -> Set[str]:
        """
        从 SQL 查询中提取潜在的表名。
        查找 FROM、JOIN、UPDATE、INSERT INTO 等之后的标识符。

        参数:
            sql_query: 要解析的 SQL 查询

        返回:
            潜在表名的集合
        """
        table_names = set()

        # 匹配 FROM、JOIN、UPDATE、INSERT INTO 等之后的表名的模式。
        # 这是启发式方法 - 并不完美，但能处理常见情况
        patterns = [
            r'\bFROM\s+([a-zA-Z0-9_\-]+)',
            r'\bJOIN\s+([a-zA-Z0-9_\-]+)',
            r'\bUPDATE\s+([a-zA-Z0-9_\-]+)',
            r'\bINSERT\s+INTO\s+([a-zA-Z0-9_\-]+)',
            r'\bTABLE\s+([a-zA-Z0-9_\-]+)',
        ]

        for pattern in patterns:
            matches = re.finditer(pattern, sql_query, re.IGNORECASE)
            for match in matches:
                table_name = match.group(1).strip()
                # 跳过已经加引号或属于别名的表名
                if not ((table_name.startswith('"') and table_name.endswith('"')) or
                       (table_name.startswith('`') and table_name.endswith('`'))):
                    table_names.add(table_name)

        return table_names

    @classmethod
    def auto_quote_identifiers(
        cls,
        sql_query: str,
        known_tables: Set[str],
        quote_char: str = '"',
        reserved_identifiers: Set[str] | None = None,
    ) -> Tuple[str, bool]:
        """
        自动给 SQL 查询中含特殊字符的表名加引号。

        参数:
            sql_query: 要处理的 SQL 查询
            known_tables: 来自数据库 schema 的已知表名集合
            quote_char: 要使用的引号字符（默认值：" 用于 PostgreSQL，MySQL 使用 `）

        返回:
            (modified_query, was_modified) 的元组
        """
        modified = False
        result_query = sql_query

        # Schema loaders may preserve mixed-case names while model output is
        # lower-case (or vice versa).  Compare case-insensitively while
        # replacing only the token present in the generated SQL.
        known_lookup = {
            str(item).strip().casefold(): str(item).strip()
            for item in (known_tables or ()) if str(item).strip()
        }
        reserved = {str(item).upper() for item in (reserved_identifiers or ())}

        # 从查询中提取潜在表名
        query_tables = cls.extract_table_names_from_query(sql_query)

        # 遍历每个需要加引号的表
        for table in query_tables:
            # SQL grammar tokens must never be rewritten even if an unusual
            # schema happens to contain a table with the same spelling.
            if table.upper() in cls.SQL_KEYWORDS:
                continue
            # Check known schema membership and either special characters or
            # a dialect reserved word (for example MySQL MATCH).
            if (
                table.casefold() in known_lookup
                and (cls.needs_quoting(table) or table.upper() in reserved)
            ):
                # 为表名加引号
                quoted = cls.quote_identifier(table, quote_char)

                # 将未加引号的出现替换为加引号的版本
                # 使用单词边界以避免部分替换
                # 处理各种情况：FROM table、JOIN table、table.column 等。
                patterns_to_replace = [
                    (rf'\b{re.escape(table)}\b(?!\s*\.)', quoted),
                    (rf'\b{re.escape(table)}\.', f'{quoted}.'),
                ]

                for pattern, replacement in patterns_to_replace:
                    new_query = re.sub(pattern, replacement, result_query, flags=re.IGNORECASE)
                    if new_query != result_query:
                        modified = True
                        result_query = new_query

        return result_query, modified


class DatabaseSpecificQuoter:  # pylint: disable=too-few-public-methods
    """获取不同数据库对应引号字符的工厂类。"""

    @staticmethod
    def get_quote_char(db_type: str) -> str:
        """
        获取某种数据库类型对应的引号字符。

        参数:
            db_type: 数据库类型（'postgresql'、'mysql' 等）

        返回:
            要使用的引号字符
        """
        if db_type.lower() in ['mysql', 'mariadb']:
            return '`'
        # PostgreSQL、SQLite、SQL Server（标准 SQL）使用双引号
        return '"'
