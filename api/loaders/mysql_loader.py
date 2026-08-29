"""将 MySQL schema 加载到 Neo4j 与 Chroma 的加载器。"""

import asyncio
import datetime
import decimal
import logging
from urllib.parse import unquote
import re
from typing import AsyncGenerator, Dict, Any, List, Tuple

import tqdm
import pymysql
from pymysql.cursors import DictCursor


from api.config import Config
from api.loaders.base_loader import BaseLoader, QueryRows
from api.storage.storage_sync import write_schema, refresh_schema


class MySQLQueryError(Exception):
    """用于 MySQL 查询执行错误抛出的异常。"""


class MySQLConnectionError(Exception):
    """用于 MySQL 连接错误抛出的异常。"""

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class MySQLLoader(BaseLoader):
    """
    用于连接 MySQL 数据库并提取 schema 信息的加载器。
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
        r'^\s*CREATE\s+DATABASE',
        r'^\s*DROP\s+DATABASE',
        r'^\s*CREATE\s+SCHEMA',
        r'^\s*DROP\s+SCHEMA',
    ]

    @staticmethod
    def _quote_identifier(identifier: str) -> str:
        """Quote a MySQL identifier, escaping embedded backticks."""
        return f"`{identifier.replace('`', '``')}`"

    @staticmethod
    def _execute_sample_query(
        cursor, table_name: str, col_name: str, sample_size: int = 3
    ) -> List[Any]:
        """
        执行查询以获取某列的随机样本值。
        使用 ORDER BY RAND() 进行随机采样的 MySQL 实现。
        """
        quoted_col = MySQLLoader._quote_identifier(col_name)
        quoted_table = MySQLLoader._quote_identifier(table_name)
        # ``table_name``/``col_name`` may legitimately contain ``%`` (for
        # example BIRD's ``Percent (%) Eligible ...`` columns).  Passing an
        # args tuple makes PyMySQL apply %-formatting to the entire query, so
        # such identifiers are mistaken for format directives.  sample_size
        # is an internal integer; render it directly and execute without args.
        safe_sample_size = int(sample_size)
        query = f"""
            SELECT DISTINCT {quoted_col}
            FROM {quoted_table}
            WHERE {quoted_col} IS NOT NULL
            ORDER BY RAND()
            LIMIT {safe_sample_size};
        """
        cursor.execute(query)

        sample_results = cursor.fetchall()
        return [row[col_name] for row in sample_results if row[col_name] is not None]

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
    def _parse_mysql_url(connection_url: str) -> Dict[str, str]:
        """
        将 MySQL 连接 URL 解析为各个组成部分。

        参数:
            connection_url: MySQL 连接 URL，格式为：
                          mysql://username:password@host:port/database

        返回:
            包含连接参数的字典
        """
        # 移除 mysql:// 前缀
        if connection_url.startswith('mysql://'):
            url = connection_url[8:]
        else:
            raise ValueError(
                "Invalid MySQL URL format. Expected "
                "mysql://username:password@host:port/database"
            )

        # 解析组成部分
        if '@' not in url:
            raise ValueError("MySQL URL must include username and host")

        credentials, host_db = url.split('@', 1)

        if ':' in credentials:
            username, password = credentials.split(':', 1)
        else:
            username = credentials
            password = ""

        if '/' not in host_db:
            raise ValueError("MySQL URL must include database name")

        host_port, database = host_db.split('/', 1)

        # 处理查询参数
        if '?' in database:
            database = database.split('?')[0]

        if ':' in host_port:
            host, port = host_port.split(':', 1)
            port = int(port)
        else:
            host = host_port
            port = 3306

        return {
            'host': unquote(host),
            'port': port,
            'user': unquote(username),
            'password': unquote(password),
            'database': unquote(database)
        }

    @staticmethod
    def _extract_schema(connection_url: str):
        """使用同步驱动连接并提取 schema。"""
        conn = None
        cursor = None
        try:
            conn_params = MySQLLoader._parse_mysql_url(connection_url)
            conn = pymysql.connect(**conn_params)
            cursor = conn.cursor(DictCursor)
            db_name = conn_params['database']
            entities = MySQLLoader.extract_tables_info(cursor, db_name)
            relationships = MySQLLoader.extract_relationships(cursor, db_name)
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
        将 MySQL 数据库中的图形数据加载到图形数据库中。

        参数:
            connection_url: MySQL 连接 URL，格式为：
                          mysql://username:password@host:port/database
            db: 可选的 Stores 句柄；未提供时回退到服务器单例。

        返回:
            Tuple[bool, str]: 成功状态与消息
        """
        try:
            yield True, "Extracting table information..."
            db_name, entities, relationships = await asyncio.to_thread(
                MySQLLoader._extract_schema, connection_url,
            )
            yield True, "Extracting relationship information..."

            # 将数据加载到图形中
            yield True, "Loading data into graph..."
            writer = refresh_schema if replace_existing else write_schema
            await writer(target_graph_id or f"{prefix}_{db_name}", entities, relationships,
                         db_name=db_name, db_url=connection_url, db=db)

            yield True, (f"MySQL schema loaded successfully. "
                         f"Found {len(entities)} tables.")

        except pymysql.MySQLError as e:
            logging.error("MySQL connection error: %s", e)
            yield False, "Failed to connect to MySQL database"
        except Exception as e:  # pylint: disable=broad-exception-caught
            logging.error("Error loading MySQL schema: %s", e)
            yield False, "Failed to load MySQL database schema"

    @staticmethod
    def extract_tables_info(cursor, db_name: str) -> Dict[str, Any]:
        """
        从 MySQL 数据库中提取表和列信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名

        返回:
            包含表信息的字典
        """
        entities = {}

        # 获取数据库中的所有表
        cursor.execute("""
            SELECT table_name, table_comment
            FROM information_schema.tables
            WHERE table_schema = %s
            AND table_type = 'BASE TABLE'
            ORDER BY table_name;
        """, (db_name,))

        tables = cursor.fetchall()

        for table_info in tqdm.tqdm(tables, desc="Extracting table information"):
            table_name = table_info['TABLE_NAME']
            table_comment = table_info['TABLE_COMMENT']

            # 获取该表的列信息
            columns_info = MySQLLoader.extract_columns_info(cursor, db_name, table_name)

            # 获取该表的外键
            foreign_keys = MySQLLoader.extract_foreign_keys(cursor, db_name, table_name)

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
    def extract_columns_info(cursor, db_name: str, table_name: str) -> Dict[str, Any]:
        """
        提取特定表的列信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            table_name: 表名

        返回:
            包含列信息的字典
        """
        cursor.execute("""
            SELECT
                column_name,
                data_type,
                is_nullable,
                column_default,
                column_key,
                column_comment
            FROM information_schema.columns
            WHERE table_schema = %s
            AND table_name = %s
            ORDER BY ordinal_position;
        """, (db_name, table_name))

        columns = cursor.fetchall()
        columns_info = {}

        for col_info in columns:
            col_name = col_info['COLUMN_NAME']
            data_type = col_info['DATA_TYPE']
            is_nullable = col_info['IS_NULLABLE']
            column_default = col_info['COLUMN_DEFAULT']
            column_key = col_info['COLUMN_KEY']
            column_comment = col_info['COLUMN_COMMENT']

            # 确定键类型
            if column_key == 'PRI':
                key_type = 'PRIMARY KEY'
            elif column_key == 'MUL':
                key_type = 'FOREIGN KEY'
            elif column_key == 'UNI':
                key_type = 'UNIQUE KEY'
            else:
                key_type = 'NONE'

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

            if column_default is not None:
                description_parts.append(f"(Default: {column_default})")

            # 提取该列的样本值（单独存储，不放入描述中）
            sample_values = MySQLLoader.extract_sample_values_for_column(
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
    def extract_foreign_keys(cursor, db_name: str, table_name: str) -> List[Dict[str, str]]:
        """
        提取特定表的外键信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            table_name: 表名

        返回:
            外键字典的列表
        """
        cursor.execute("""
            SELECT
                constraint_name,
                column_name,
                referenced_table_name,
                referenced_column_name
            FROM information_schema.key_column_usage
            WHERE table_schema = %s
            AND table_name = %s
            AND referenced_table_name IS NOT NULL
            ORDER BY constraint_name, ordinal_position;
        """, (db_name, table_name))

        foreign_keys = []
        for fk_info in cursor.fetchall():
            foreign_keys.append({
                'constraint_name': fk_info['CONSTRAINT_NAME'],
                'column': fk_info['COLUMN_NAME'],
                'referenced_table': fk_info['REFERENCED_TABLE_NAME'],
                'referenced_column': fk_info['REFERENCED_COLUMN_NAME']
            })

        return foreign_keys

    @staticmethod
    def extract_relationships(cursor, db_name: str) -> Dict[str, List[Dict[str, str]]]:
        """
        从数据库中提取所有关系信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名

        返回:
            包含关系信息的字典
        """
        cursor.execute("""
            SELECT
                table_name,
                constraint_name,
                column_name,
                referenced_table_name,
                referenced_column_name
            FROM information_schema.key_column_usage
            WHERE table_schema = %s
            AND referenced_table_name IS NOT NULL
            ORDER BY table_name, constraint_name;
        """, (db_name,))

        relationships = {}
        for rel_info in cursor.fetchall():
            constraint_name = rel_info['CONSTRAINT_NAME']

            if constraint_name not in relationships:
                relationships[constraint_name] = []

            relationships[constraint_name].append({
                'from': rel_info['TABLE_NAME'],
                'to': rel_info['REFERENCED_TABLE_NAME'],
                'source_column': rel_info['COLUMN_NAME'],
                'target_column': rel_info['REFERENCED_COLUMN_NAME'],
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
        if first_word in MySQLLoader.SCHEMA_MODIFYING_OPERATIONS:
            # 额外进行更精确检测的模式匹配
            for pattern in MySQLLoader.SCHEMA_PATTERNS:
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

            success, message = False, ""
            async for progress_success, progress_message in MySQLLoader.load(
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
        在 MySQL 数据库上执行 SQL 查询并返回结果。

        参数:
            sql_query: 要执行的 SQL 查询
            db_url: MySQL 连接 URL，格式为：
                    mysql://username:password@host:port/database

        返回:
            包含查询结果的字典列表
        """
        try:
            # 解析连接 URL
            conn_params = MySQLLoader._parse_mysql_url(db_url)

            # 连接到 MySQL 数据库
            conn = pymysql.connect(**conn_params)
            cursor = conn.cursor(DictCursor)

            # 执行 SQL 查询
            cursor.execute(sql_query)

            # 检查查询是否返回结果（SELECT 查询）
            if cursor.description is not None:
                # 这是 SELECT 查询或类似的返回行的查询
                results = cursor.fetchmany(Config.QUERY_MAX_ROWS + 1)
                result_list = QueryRows(
                    truncated=len(results) > Config.QUERY_MAX_ROWS,
                    row_limit=Config.QUERY_MAX_ROWS,
                )
                for row in results[:Config.QUERY_MAX_ROWS]:
                    # 序列化每个值以确保 JSON 兼容性
                    serialized_row = {
                        key: MySQLLoader._serialize_value(value)
                        for key, value in row.items()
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

        except pymysql.MySQLError as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            logging.error("MySQL query execution error: %s", e)
            raise MySQLQueryError(f"MySQL query execution error: {str(e)}") from e
        except Exception as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            logging.error("Error executing SQL query: %s", e)
            raise MySQLQueryError(f"Error executing SQL query: {str(e)}") from e
