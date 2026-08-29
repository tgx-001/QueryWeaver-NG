"""将 PostgreSQL schema 加载到 Neo4j 与 Chroma 的加载器。"""

import asyncio
import re
import datetime
import decimal
import logging
from typing import AsyncGenerator, Dict, Any, List, Tuple
from urllib.parse import urlparse, parse_qs, unquote

import psycopg2
from psycopg2 import sql
import tqdm

from api.config import Config
from api.loaders.base_loader import BaseLoader, QueryRows  # pylint: disable=import-error
from api.storage.storage_sync import write_schema, refresh_schema  # pylint: disable=import-error

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class PostgreSQLQueryError(Exception):
    """当 PostgreSQL 查询执行失败时抛出的异常。"""


class PostgreSQLConnectionError(Exception):
    """当 PostgreSQL 连接失败时抛出的异常。"""


class PostgresLoader(BaseLoader):
    """
    用于连接 PostgreSQL 数据库并提取 schema 信息的加载器。
    """

    # 会修改数据库 schema 的 DDL 操作  # pylint: disable=duplicate-code
    SCHEMA_MODIFYING_OPERATIONS = {
        'CREATE', 'ALTER', 'DROP', 'RENAME', 'TRUNCATE'
    }

    # 影响 schema 的操作的更多特定模式
    SCHEMA_PATTERNS = [  # pylint: disable=duplicate-code
        r'^\s*CREATE\s+TABLE',
        r'^\s*CREATE\s+INDEX',
        r'^\s*CREATE\s+UNIQUE\s+INDEX',
        r'^\s*ALTER\s+TABLE',
        r'^\s*DROP\s+TABLE',
        r'^\s*DROP\s+INDEX',
        r'^\s*RENAME\s+TABLE',
        r'^\s*TRUNCATE\s+TABLE',
        r'^\s*CREATE\s+VIEW',
        r'^\s*DROP\s+VIEW',
        r'^\s*CREATE\s+SCHEMA',
        r'^\s*DROP\s+SCHEMA',
    ]

    @staticmethod
    def _execute_sample_query(
        cursor: Any, table_name: str, col_name: str, sample_size: int = 3
    ) -> List[Any]:
        """
        执行查询以获取某列的随机样本值。
        使用 ORDER BY RANDOM() 进行随机采样的 PostgreSQL 实现。
        """
        query = sql.SQL("""
            SELECT {col}
            FROM (
                SELECT DISTINCT {col}
                FROM {table}
                WHERE {col} IS NOT NULL
            ) AS distinct_vals
            ORDER BY RANDOM()
            LIMIT %s;
        """).format(
            col=sql.Identifier(col_name),
            table=sql.Identifier(table_name)
        )
        cursor.execute(query, (sample_size,))
        sample_results = cursor.fetchall()
        return [row[0] for row in sample_results if row[0] is not None]

    @staticmethod
    def _serialize_value(value):
        """
        将无法直接 JSON 序列化的值转换为可 JSON 序列化的格式。

        参数:
            value: 要序列化的值

        返回:
            该值的可 JSON 序列化版本
        """
        if isinstance(value, (datetime.date, datetime.datetime)):
            return value.isoformat()
        if isinstance(value, datetime.time):
            return value.isoformat()
        if isinstance(value, decimal.Decimal):
            return float(value)
        if value is None:
            return None
        return value

    @staticmethod
    def parse_schema_from_url(connection_url: str) -> str:
        """
        从连接 URL 的 options 参数中解析 search_path。

        options 参数遵循 PostgreSQL 的 libpq 格式：
        postgresql://user:pass@host:port/db?options=-csearch_path%3Dschema_name

        参数:
            connection_url: PostgreSQL 连接 URL

        返回:
            search_path 中的第一个 schema；若未指定则返回 'public'
        """
        try:
            parsed = urlparse(connection_url)
            query_params = parse_qs(parsed.query)

            options = query_params.get('options', [])
            if not options:
                return 'public'

            options_str = unquote(options[0])

            # 从 options 中解析 -c search_path=value
            # 格式可以是: -csearch_path=schema 或 -c search_path=schema
            # 匹配逗号分隔的 schema 标记（支持逗号后的空格）。
            match = re.search(r'-c\s*search_path\s*=\s*([^\s,]+(?:\s*,\s*[^\s,]+)*)', options_str, re.IGNORECASE)
            if match:
                search_path = match.group(1)
                schemas = search_path.split(',')
                for s in schemas:
                    s = s.strip().strip('"\'')
                    if s and s != '$user':
                        return s
                return 'public'

            return 'public'

        except Exception:  # pylint: disable=broad-exception-caught
            return 'public'

    @staticmethod
    def _extract_schema(connection_url: str):
        """使用同步驱动连接并提取 schema。"""
        conn = None
        cursor = None
        try:
            schema = PostgresLoader.parse_schema_from_url(connection_url)
            conn = psycopg2.connect(connection_url)
            cursor = conn.cursor()
            cursor.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            db_name = connection_url.split('/')[-1].split('?')[0]
            entities = PostgresLoader.extract_tables_info(cursor, schema)
            relationships = PostgresLoader.extract_relationships(cursor, schema)
            return db_name, entities, relationships
        finally:
            if cursor is not None:
                cursor.close()
            if conn is not None:
                conn.close()

    @staticmethod
    async def load(  # pylint: disable=arguments-differ
        prefix: str,
        connection_url: str,
        db=None,
        *,
        target_graph_id: str | None = None,
        replace_existing: bool = False,
    ) -> AsyncGenerator[tuple[bool, str], None]:
        """
        将 PostgreSQL 数据库中的图形数据加载到图形数据库中。

        参数:
            connection_url: PostgreSQL 连接 URL，格式为：
                        postgresql://username:password@host:port/database
                        可选地通过 options 参数指定 schema：
                        postgresql://...?options=-csearch_path%3Dschema_name
            db: 可选的 Stores 句柄；未提供时回退到服务器单例。

        返回:
            Tuple[bool, str]: 成功状态与消息
        """
        try:
            yield True, "Extracting table information..."
            db_name, entities, relationships = await asyncio.to_thread(
                PostgresLoader._extract_schema, connection_url,
            )
            yield True, "Extracting relationship information..."

            yield True, "Loading data into graph..."
            # 双存储写入：先写 Neo4j（图形），再写 Chroma（向量）
            writer = refresh_schema if replace_existing else write_schema
            await writer(target_graph_id or f"{prefix}_{db_name}", entities, relationships,
                         db_name=db_name, db_url=connection_url, db=db)

            yield True, (f"PostgreSQL schema loaded successfully. "
                         f"Found {len(entities)} tables.")

        except psycopg2.Error as e:
            logging.error("PostgreSQL connection error: %s", e)
            yield False, "Failed to connect to PostgreSQL database"
        except Exception as e:  # pylint: disable=broad-exception-caught
            logging.error("Error loading PostgreSQL schema: %s", e)
            yield False, "Failed to load PostgreSQL database schema"

    @staticmethod
    def extract_tables_info(cursor: Any, schema: str = 'public') -> Dict[str, Any]:
        """
        从 PostgreSQL 数据库中提取表和列信息。

        参数:
            cursor: 数据库游标
            schema: 要从中提取表的数据库 schema（默认值：'public'）

        返回:
            包含表信息的字典
        """
        entities = {}

        # 获取指定 schema 中的所有表
        cursor.execute("""
            SELECT table_name, table_comment
            FROM information_schema.tables t
            LEFT JOIN (
                SELECT schemaname, tablename, description as table_comment
                FROM pg_tables pt
                JOIN pg_class pc ON pc.relname = pt.tablename
                JOIN pg_namespace pn ON pn.oid = pc.relnamespace AND pn.nspname = pt.schemaname
                JOIN pg_description pd ON pd.objoid = pc.oid AND pd.objsubid = 0
                WHERE pt.schemaname = %s
            ) tc ON tc.tablename = t.table_name
            WHERE t.table_schema = %s
            AND t.table_type = 'BASE TABLE'
            ORDER BY t.table_name;
        """, (schema, schema))

        tables = cursor.fetchall()

        for table_name, table_comment in tqdm.tqdm(tables, desc="Extracting table information"):
            table_name = table_name.strip()

            # 获取该表的列信息
            columns_info = PostgresLoader.extract_columns_info(cursor, table_name, schema)

            # 获取该表的外键
            foreign_keys = PostgresLoader.extract_foreign_keys(cursor, table_name, schema)

            # 生成表描述
            table_description = table_comment if table_comment else f"Table: {table_name}"

            # 获取用于批量嵌入的列描述
            col_descriptions = [col_info['description'] for col_info in columns_info.values()]

            entities[table_name] = {
                'description': table_description,
                'columns': columns_info,
                'foreign_keys': foreign_keys,
                'col_descriptions': col_descriptions
            }

        return entities

    @staticmethod
    def extract_columns_info(cursor: Any, table_name: str, schema: str = 'public') -> Dict[str, Any]:
        """
        提取特定表的列信息。

        参数:
            cursor: 数据库游标
            table_name: 表名
            schema: 数据库 schema（默认值：'public'）

        返回:
            包含列信息的字典
        """
        cursor.execute("""
            SELECT
                c.column_name,
                c.data_type,
                c.is_nullable,
                c.column_default,
                CASE
                    WHEN pk.column_name IS NOT NULL THEN 'PRIMARY KEY'
                    WHEN fk.column_name IS NOT NULL THEN 'FOREIGN KEY'
                    WHEN uq.column_name IS NOT NULL THEN 'UNIQUE KEY'
                    ELSE 'NONE'
                END as key_type,
                COALESCE(pgd.description, '') as column_comment
            FROM information_schema.columns c
            LEFT JOIN (
                SELECT ku.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage ku
                    ON tc.constraint_name = ku.constraint_name
                    AND tc.constraint_schema = ku.constraint_schema
                WHERE tc.table_name = %s
                AND tc.table_schema = %s
                AND tc.constraint_type = 'PRIMARY KEY'
            ) pk ON pk.column_name = c.column_name
            LEFT JOIN (
                SELECT ku.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage ku
                    ON tc.constraint_name = ku.constraint_name
                    AND tc.constraint_schema = ku.constraint_schema
                WHERE tc.table_name = %s
                AND tc.table_schema = %s
                AND tc.constraint_type = 'FOREIGN KEY'
            ) fk ON fk.column_name = c.column_name
            LEFT JOIN (
                SELECT ku.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage ku
                    ON tc.constraint_name = ku.constraint_name
                    AND tc.constraint_schema = ku.constraint_schema
                WHERE tc.table_name = %s
                AND tc.table_schema = %s
                AND tc.constraint_type = 'UNIQUE'
            ) uq ON uq.column_name = c.column_name
            LEFT JOIN pg_namespace pn ON pn.nspname = c.table_schema
            LEFT JOIN pg_class pc ON pc.relname = c.table_name AND pc.relnamespace = pn.oid
            LEFT JOIN pg_attribute pa ON pa.attrelid = pc.oid AND pa.attname = c.column_name
            LEFT JOIN pg_description pgd ON pgd.objoid = pc.oid AND pgd.objsubid = pa.attnum
            WHERE c.table_name = %s
            AND c.table_schema = %s
            ORDER BY c.ordinal_position;
        """, (table_name, schema, table_name, schema, table_name, schema,
              table_name, schema))

        columns = cursor.fetchall()
        columns_info = {}

        for col_name, data_type, is_nullable, column_default, key_type, column_comment in columns:
            col_name = col_name.strip()

            # 生成列描述
            description_parts = []
            if column_comment:
                description_parts.append(column_comment)
            else:
                description_parts.append(f"Column {col_name} of type {data_type}")

            if key_type != 'NONE':
                description_parts.append(f"({key_type})")

            if is_nullable == 'NO':
                description_parts.append("(NOT NULL)")

            if column_default:
                description_parts.append(f"(Default: {column_default})")

            # 提取该列的样本值（单独存储，不放入描述中）
            sample_values = PostgresLoader.extract_sample_values_for_column(
                cursor, table_name, col_name
            )

            columns_info[col_name] = {
                'type': data_type,
                'null': is_nullable,
                'key': key_type,
                'description': ' '.join(description_parts),
                'default': column_default,
                'sample_values': sample_values
            }


        return columns_info

    @staticmethod
    def extract_foreign_keys(cursor: Any, table_name: str, schema: str = 'public') -> List[Dict[str, str]]:
        """
        提取特定表的外键信息。

        参数:
            cursor: 数据库游标
            table_name: 表名
            schema: 数据库 schema（默认值：'public'）

        返回:
            外键字典的列表
        """
        cursor.execute("""
            SELECT
                tc.constraint_name,
                kcu.column_name,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_name = %s
            AND tc.table_schema = %s;
        """, (table_name, schema))

        foreign_keys = []
        for constraint_name, column_name, foreign_table, foreign_column in cursor.fetchall():
            foreign_keys.append({
                'constraint_name': constraint_name.strip(),
                'column': column_name.strip(),
                'referenced_table': foreign_table.strip(),
                'referenced_column': foreign_column.strip()
            })

        return foreign_keys

    @staticmethod
    def extract_relationships(cursor: Any, schema: str = 'public') -> Dict[str, List[Dict[str, str]]]:
        """
        从数据库中提取所有关系信息。

        参数:
            cursor: 数据库游标
            schema: 数据库 schema（默认值：'public'）

        返回:
            包含关系信息的字典
        """
        cursor.execute("""
            SELECT
                tc.table_name,
                tc.constraint_name,
                kcu.column_name,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
                AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_schema = %s
            ORDER BY tc.table_name, tc.constraint_name;
        """, (schema,))

        relationships = {}
        for (table_name, constraint_name, column_name,
             foreign_table, foreign_column) in cursor.fetchall():
            table_name = table_name.strip()
            constraint_name = constraint_name.strip()

            if constraint_name not in relationships:
                relationships[constraint_name] = []

            relationships[constraint_name].append({
                'from': table_name,
                'to': foreign_table.strip(),
                'source_column': column_name.strip(),
                'target_column': foreign_column.strip(),
                'note': f'Foreign key constraint: {constraint_name}'
            })

        return relationships

    @staticmethod
    def is_schema_modifying_query(sql_query: str) -> Tuple[bool, str]:
        """
        检查 SQL 查询是否修改数据库 schema。

        参数:
            sql_query: 要检查的 SQL 查询

        返回:
            (is_schema_modifying, operation_type) 的元组
        """
        if not sql_query or not sql_query.strip():
            return False, ""

        # 清理并规范化查询
        normalized_query = sql_query.strip().upper()

        # 检查基本的 DDL 操作
        first_word = normalized_query.split()[0] if normalized_query.split() else ""
        if first_word in PostgresLoader.SCHEMA_MODIFYING_OPERATIONS:
            # 额外进行更精确检测的模式匹配
            for pattern in PostgresLoader.SCHEMA_PATTERNS:
                if re.match(pattern, normalized_query, re.IGNORECASE):
                    return True, first_word

            # 如果它是已知的 DDL 操作但未匹配到特定模式，
            # 仍将其视为 schema 修改操作（宁可保守处理）
            return True, first_word

        return False, ""

    @staticmethod
    async def refresh_graph_schema(graph_id: str, db_url: str, db=None) -> Tuple[bool, str]:
        """
        通过清除现有数据并从数据库重新加载来刷新图形 schema。

        参数:
            graph_id: 要刷新的图形 ID
            db_url: 数据库连接 URL
            db: 可选的 Stores 句柄；未提供时回退到服务器单例。

        返回:
            (success, message) 的元组
        """
        try:
            logging.info("Schema modification detected. Refreshing graph schema.")

            # 重新提取并原子地替换确切的目标。切勿通过使用下划线
            # 拆分图形 ID 来推导命名空间边界。
            success, message = False, ""
            async for progress_success, progress_message in PostgresLoader.load(
                "", db_url, db=db, target_graph_id=graph_id, replace_existing=True,
            ):
                success, message = progress_success, progress_message

            if success:
                logging.info("Graph schema refreshed successfully.")
                return True, message

            logging.error("Schema refresh failed")
            return False, "Failed to reload schema"

        except Exception as e:  # pylint: disable=broad-exception-caught
            # 记录错误并返回失败
            logging.error("Error refreshing graph schema: %s", str(e))
            error_msg = "Error refreshing graph schema"
            logging.error(error_msg)
            return False, error_msg

    @staticmethod
    def execute_sql_query(sql_query: str, db_url: str) -> List[Dict[str, Any]]:
        """
        在 PostgreSQL 数据库上执行 SQL 查询并返回结果。

        参数:
            sql_query: 要执行的 SQL 查询
            db_url: PostgreSQL 连接 URL，格式为：
                    postgresql://username:password@host:port/database

        返回:
            包含查询结果的字典列表
        """
        try:
            # 连接到 PostgreSQL 数据库
            conn = psycopg2.connect(db_url)
            cursor = conn.cursor()

            # 执行 SQL 查询
            cursor.execute(sql_query)

            # 检查查询是否返回结果（SELECT 查询）
            if cursor.description is not None:
                # 这是 SELECT 查询或类似的返回行的查询
                columns = [desc[0] for desc in cursor.description]
                results = cursor.fetchmany(Config.QUERY_MAX_ROWS + 1)
                truncated = len(results) > Config.QUERY_MAX_ROWS
                result_list = QueryRows(
                    truncated=truncated, row_limit=Config.QUERY_MAX_ROWS
                )
                for row in results[:Config.QUERY_MAX_ROWS]:
                    # 序列化每个值以确保 JSON 兼容性
                    serialized_row = {
                        columns[i]: PostgresLoader._serialize_value(row[i])
                        for i in range(len(columns))
                    }
                    result_list.append(serialized_row)
            else:
                # 这是 INSERT、UPDATE、DELETE 或其他非 SELECT 查询
                # 返回有关该操作的信息
                affected_rows = cursor.rowcount
                sql_type = sql_query.strip().split()[0].upper()

                if sql_type in ['INSERT', 'UPDATE', 'DELETE']:
                    result_list = QueryRows([{
                        "operation": sql_type,
                        "affected_rows": affected_rows,
                        "status": "success"
                    }])
                else:
                    # 针对其他类型的查询（CREATE、DROP 等）
                    result_list = QueryRows([{
                        "operation": sql_type,
                        "status": "success"
                    }])

            # 为写操作提交事务
            conn.commit()

            # 关闭数据库连接
            cursor.close()
            conn.close()

            return result_list

        except psycopg2.Error as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            raise PostgreSQLConnectionError(f"PostgreSQL query execution error: {str(e)}") from e
        except Exception as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            raise PostgreSQLQueryError(f"Error executing SQL query: {str(e)}") from e
