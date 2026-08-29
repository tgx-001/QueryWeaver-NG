"""将 Snowflake schema 加载到 Neo4j 与 Chroma 的加载器。"""

import asyncio
import base64
import datetime
import decimal
import logging
import re
from typing import AsyncGenerator, Dict, Any, List, Tuple
from urllib.parse import urlparse, parse_qs, unquote

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization

import tqdm
import snowflake.connector
from snowflake.connector import DictCursor

from api.config import Config
from api.loaders.base_loader import BaseLoader, QueryRows
from api.storage.storage_sync import write_schema, refresh_schema


class SnowflakeQueryError(Exception):
    """用于 Snowflake 查询执行错误抛出的异常。"""


class SnowflakeConnectionError(Exception):
    """用于 Snowflake 连接错误抛出的异常。"""


logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class SnowflakeLoader(BaseLoader):
    """
    用于连接 Snowflake 数据库并提取 schema 信息的加载器。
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
    def _validate_identifier(identifier: str, identifier_type: str = "identifier") -> None:
        """
        验证标识符（表名、列名、数据库名、schema 名）是否安全。

        参数:
            identifier: 要验证的标识符
            identifier_type: 标识符的类型，用于错误消息

        异常:
            ValueError: 若标识符包含非法字符则抛出
        """
        # 允许字母数字、下划线、美元符号，并将其长度限制在合理范围内
        # 加引号后，Snowflake 标识符可以包含这些字符
        if not re.match(r'^[A-Za-z0-9_$]+$', identifier):
            raise ValueError(
                f"Invalid {identifier_type}: {identifier!r}. "
                "Only alphanumeric characters, underscore, and dollar sign are allowed."
            )
        if len(identifier) > 255:
            raise ValueError(f"Invalid {identifier_type}: exceeds maximum length of 255")

    @staticmethod
    def _quote_identifier(identifier: str) -> str:
        """
        通过转义双引号来安全地给 Snowflake 标识符加引号。

        参数:
            identifier: 要加引号的标识符

        返回:
            可安全用于 SQL 插值的加引号标识符
        """
        # 通过把双引号翻倍来转义任何现有的双引号
        escaped = identifier.replace('"', '""')
        return f'"{escaped}"'

    @staticmethod
    def _execute_sample_query(
        cursor, table_name: str, col_name: str, sample_size: int = 3
    ) -> List[Any]:
        """
        执行查询以获取某列的随机样本值。
        使用 SAMPLE 进行随机采样的 Snowflake 实现。
        """
        # 验证标识符以防范 SQL 注入
        SnowflakeLoader._validate_identifier(table_name, "table name")
        SnowflakeLoader._validate_identifier(col_name, "column name")

        # 验证 sample_size 为正整数
        if not isinstance(sample_size, int) or sample_size <= 0:
            raise ValueError(f"sample_size must be a positive integer, got {sample_size!r}")

        # 安全地给标识符加引号
        quoted_table = SnowflakeLoader._quote_identifier(table_name)
        quoted_col = SnowflakeLoader._quote_identifier(col_name)

        # 按 10 倍过量采样，以提高在过滤之后获得 sample_size 个
        # 不同非空值的几率（Snowflake 的 SAMPLE 子句返回的是近似的
        # 行数，且行中可能包含 NULL 或重复值）
        sample_rows = sample_size * 10

        query = f"""
            SELECT DISTINCT {quoted_col}
            FROM {quoted_table} SAMPLE ({sample_rows} ROWS)
            WHERE {quoted_col} IS NOT NULL
            LIMIT %s;
        """
        cursor.execute(query, (sample_size,))

        sample_results = cursor.fetchall()
        # DictCursor 返回字典；按名称提取列值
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
    def _parse_snowflake_url(connection_url: str) -> Dict[str, Any]:  # pylint: disable=too-many-locals
        """
        将 Snowflake 连接 URL 解析为各个组成部分。

        支持两种认证模式：
          - 密码: snowflake://user:pass@account/db/schema?warehouse=WH
          - 密钥对: snowflake://user@account/db/schema?warehouse=WH&private_key=BASE64_PEM
            （可选附带 &private_key_passphrase=PASSPHRASE）

        参数:
            connection_url: Snowflake 连接 URL

        返回:
            用于 snowflake.connector.connect() 的连接参数字典
        """
        if not connection_url.startswith('snowflake://'):
            raise ValueError(
                "Invalid Snowflake URL format. Expected "
                "snowflake://username:password@account/database/schema?warehouse=warehouse_name"
            )

        parsed = urlparse(connection_url)

        if not parsed.username:
            raise ValueError("Snowflake URL must include username")

        username = unquote(parsed.username)
        password = unquote(parsed.password or "")

        if not parsed.hostname:
            raise ValueError("Snowflake URL must include account")
        account = unquote(parsed.hostname)

        path_parts = [p for p in parsed.path.split('/') if p]
        if len(path_parts) < 1:
            raise ValueError("Snowflake URL must include database name")

        database = unquote(path_parts[0])
        schema = unquote(path_parts[1]) if len(path_parts) > 1 else "PUBLIC"

        query_params = parse_qs(parsed.query)
        warehouse = query_params.get('warehouse', ['COMPUTE_WH'])[0]
        role = query_params.get('role', [None])[0]

        # 验证所有标识符
        SnowflakeLoader._validate_identifier(database, "database")
        SnowflakeLoader._validate_identifier(schema, "schema")
        SnowflakeLoader._validate_identifier(warehouse, "warehouse")

        conn_params: Dict[str, Any] = {
            'user': username,
            'account': account,
            'database': database,
            'schema': schema,
            'warehouse': warehouse,
            'login_timeout': 30,
            'network_timeout': 60,
        }
        if role:
            SnowflakeLoader._validate_identifier(role, "role")
            conn_params['role'] = role

        # 检查密钥对认证
        private_key_b64 = query_params.get('private_key', [None])[0]
        if private_key_b64:
            passphrase = query_params.get('private_key_passphrase', [None])[0]
            passphrase_bytes = passphrase.encode() if passphrase else None

            try:
                # 同时处理标准与 URL 安全的 base64（浏览器在对查询参数
                # 进行 URL 编码时可能把 '+' 转换为空格）
                cleaned_b64 = private_key_b64.replace(' ', '+')
                pem_bytes = base64.b64decode(cleaned_b64)
                private_key = serialization.load_pem_private_key(
                    pem_bytes,
                    password=passphrase_bytes,
                    backend=default_backend(),
                )
                conn_params['private_key'] = private_key.private_bytes(
                    encoding=serialization.Encoding.DER,
                    format=serialization.PrivateFormat.PKCS8,
                    encryption_algorithm=serialization.NoEncryption(),
                )
            except Exception as e:
                raise ValueError(f"Failed to load private key: {e}") from e
        else:
            conn_params['password'] = password

        return conn_params

    @staticmethod
    def _extract_schema(connection_url: str):
        """使用同步驱动连接并提取 schema。"""
        conn = None
        cursor = None
        try:
            conn_params = SnowflakeLoader._parse_snowflake_url(connection_url)
            conn = snowflake.connector.connect(**conn_params)
            cursor = conn.cursor(DictCursor)
            db_name = conn_params['database']
            schema_name = conn_params['schema'].upper()
            entities = SnowflakeLoader.extract_tables_info(cursor, db_name, schema_name)
            relationships = SnowflakeLoader.extract_relationships(
                cursor, db_name, schema_name,
            )
            return db_name, entities, relationships
        finally:
            if cursor is not None:
                cursor.close()
            if conn is not None:
                conn.close()

    @staticmethod
    async def load(
        prefix: str, connection_url: str, db=None, *,
        target_graph_id: str | None = None,
        replace_existing: bool = False,
    ) -> AsyncGenerator[
        tuple[bool, str], None
    ]:
        """
        将 Snowflake 数据库中的图形数据加载到图形数据库中。

        参数:
            connection_url: Snowflake 连接 URL，格式为：
              snowflake://username:password@account/database/schema?warehouse=warehouse_name

        返回:
            Tuple[bool, str]: 成功状态与消息
        """
        try:
            yield True, "Extracting table information..."
            db_name, entities, relationships = await asyncio.to_thread(
                SnowflakeLoader._extract_schema, connection_url,
            )
            yield True, "Extracting relationship information..."

            # 将数据加载到图形中
            yield True, "Loading data into graph..."
            writer = refresh_schema if replace_existing else write_schema
            await writer(target_graph_id or f"{prefix}_{db_name}", entities, relationships,
                         db_name=db_name, db_url=connection_url, db=db)

            yield True, (f"Snowflake schema loaded successfully. "
                         f"Found {len(entities)} tables.")

        except snowflake.connector.Error as e:
            logging.error("Snowflake error: %s", e)
            yield False, f"Snowflake error: {e}"
        except Exception as e:  # pylint: disable=broad-exception-caught
            logging.error("Error loading Snowflake schema: %s", e)
            yield False, f"Failed to load Snowflake database schema: {e}"

    @staticmethod
    def extract_tables_info(cursor, db_name: str, schema_name: str) -> Dict[str, Any]:
        """
        从 Snowflake 数据库中提取表和列信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            schema_name: Schema 名

        返回:
            包含表信息的字典
        """
        # 验证标识符以防范 SQL 注入
        SnowflakeLoader._validate_identifier(db_name, "database name")
        SnowflakeLoader._validate_identifier(schema_name, "schema name")

        entities = {}

        # 获取 schema 中的所有表
        # 对数据库名使用加引号标识符，对 schema_name 使用参数化
        quoted_db = SnowflakeLoader._quote_identifier(db_name)
        cursor.execute(f"""
            SELECT TABLE_NAME, COMMENT
            FROM {quoted_db}.INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = %s
            AND TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME;
        """, (schema_name,))

        tables = cursor.fetchall()

        for table_info in tqdm.tqdm(tables, desc="Extracting table information"):
            table_name = table_info['TABLE_NAME']
            table_comment = table_info['COMMENT']

            # 获取该表的列信息
            columns_info = SnowflakeLoader.extract_columns_info(
                cursor, db_name, schema_name, table_name
            )

            # 获取该表的外键
            foreign_keys = SnowflakeLoader.extract_foreign_keys(
                cursor, db_name, schema_name, table_name
            )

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
    def extract_columns_info(  # pylint: disable=too-many-locals
        cursor, db_name: str, schema_name: str, table_name: str
    ) -> Dict[str, Any]:
        """
        提取特定表的列信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            schema_name: Schema 名
            table_name: 表名

        返回:
            包含列信息的字典
        """
        # 验证标识符以防范 SQL 注入
        SnowflakeLoader._validate_identifier(db_name, "database name")
        SnowflakeLoader._validate_identifier(schema_name, "schema name")
        SnowflakeLoader._validate_identifier(table_name, "table name")

        quoted_db = SnowflakeLoader._quote_identifier(db_name)

        cursor.execute(f"""
            SELECT
                COLUMN_NAME,
                DATA_TYPE,
                IS_NULLABLE,
                COLUMN_DEFAULT,
                COMMENT
            FROM {quoted_db}.INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = %s
            AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION;
        """, (schema_name, table_name))

        columns = cursor.fetchall()
        columns_info = {}

        # 使用 Snowflake 的 SHOW 命令获取主键信息
        quoted_table = SnowflakeLoader._quote_identifier(table_name)
        quoted_schema = SnowflakeLoader._quote_identifier(schema_name)
        cursor.execute(f"SHOW PRIMARY KEYS IN TABLE {quoted_db}.{quoted_schema}.{quoted_table}")
        primary_keys = {row['column_name'] for row in cursor.fetchall()}

        # 使用 Snowflake 的 SHOW IMPORTED KEYS 获取外键列
        cursor.execute(f"SHOW IMPORTED KEYS IN TABLE {quoted_db}.{quoted_schema}.{quoted_table}")
        foreign_keys_cols = {row['fk_column_name'] for row in cursor.fetchall()}

        for col_info in columns:
            col_name = col_info['COLUMN_NAME']
            data_type = col_info['DATA_TYPE']
            is_nullable = col_info['IS_NULLABLE']
            column_default = col_info['COLUMN_DEFAULT']
            column_comment = col_info['COMMENT']

            # 确定键类型
            if col_name in primary_keys:
                key_type = 'PRIMARY KEY'
            elif col_name in foreign_keys_cols:
                key_type = 'FOREIGN KEY'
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
            sample_values = SnowflakeLoader.extract_sample_values_for_column(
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
    def extract_foreign_keys(
        cursor, db_name: str, schema_name: str, table_name: str
    ) -> List[Dict[str, str]]:
        """
        提取特定表的外键信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            schema_name: Schema 名
            table_name: 表名

        返回:
            外键字典的列表
        """
        # 验证标识符以防范 SQL 注入
        SnowflakeLoader._validate_identifier(db_name, "database name")
        SnowflakeLoader._validate_identifier(schema_name, "schema name")
        SnowflakeLoader._validate_identifier(table_name, "table name")

        quoted_db = SnowflakeLoader._quote_identifier(db_name)
        quoted_schema = SnowflakeLoader._quote_identifier(schema_name)
        quoted_table = SnowflakeLoader._quote_identifier(table_name)

        # 使用 Snowflake 的 SHOW IMPORTED KEYS 获取外键信息
        cursor.execute(f"SHOW IMPORTED KEYS IN TABLE {quoted_db}.{quoted_schema}.{quoted_table}")

        foreign_keys = []
        for fk_info in cursor.fetchall():
            foreign_keys.append({
                'constraint_name': fk_info['fk_name'],
                'column': fk_info['fk_column_name'],
                'referenced_table': fk_info['pk_table_name'],
                'referenced_column': fk_info['pk_column_name']
            })

        return foreign_keys

    @staticmethod
    def extract_relationships(
        cursor, db_name: str, schema_name: str
    ) -> Dict[str, List[Dict[str, str]]]:
        """
        从数据库中提取所有关系信息。

        参数:
            cursor: 数据库游标
            db_name: 数据库名
            schema_name: Schema 名

        返回:
            包含关系信息的字典
        """
        # 验证标识符以防范 SQL 注入
        SnowflakeLoader._validate_identifier(db_name, "database name")
        SnowflakeLoader._validate_identifier(schema_name, "schema name")

        quoted_db = SnowflakeLoader._quote_identifier(db_name)
        quoted_schema = SnowflakeLoader._quote_identifier(schema_name)

        # 对每张表使用 Snowflake 的 SHOW IMPORTED KEYS 来获取关系
        cursor.execute(f"""
            SELECT TABLE_NAME
            FROM {quoted_db}.INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = %s
            AND TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME;
        """, (schema_name,))
        tables = [row['TABLE_NAME'] for row in cursor.fetchall()]

        relationships = {}
        for tbl in tables:
            SnowflakeLoader._validate_identifier(tbl, "table name")
            quoted_table = SnowflakeLoader._quote_identifier(tbl)
            cursor.execute(
                f"SHOW IMPORTED KEYS IN TABLE {quoted_db}.{quoted_schema}.{quoted_table}"
            )
            for rel_info in cursor.fetchall():
                constraint_name = rel_info['fk_name']

                if constraint_name not in relationships:
                    relationships[constraint_name] = []

                relationships[constraint_name].append({
                    'from': rel_info['fk_table_name'],
                    'to': rel_info['pk_table_name'],
                    'source_column': rel_info['fk_column_name'],
                    'target_column': rel_info['pk_column_name'],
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
        if first_word in SnowflakeLoader.SCHEMA_MODIFYING_OPERATIONS:
            # 额外进行更精确检测的模式匹配
            for pattern in SnowflakeLoader.SCHEMA_PATTERNS:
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

        返回:
            (success, message) 的元组
        """
        try:
            logging.info("Schema modification detected. Refreshing graph schema.")

            success = False
            message = ""
            async for progress_tuple in SnowflakeLoader.load(
                "", db_url, db=db, target_graph_id=graph_id, replace_existing=True,
            ):
                success, message = progress_tuple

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
        在 Snowflake 数据库上执行 SQL 查询并返回结果。

        参数:
            sql_query: 要执行的 SQL 查询
            db_url: Snowflake 连接 URL，格式为：
                    snowflake://username:password@account/database/schema?warehouse=warehouse_name

        返回:
            包含查询结果的字典列表
        """
        try:
            # 解析连接 URL
            conn_params = SnowflakeLoader._parse_snowflake_url(db_url)

            # 连接到 Snowflake 数据库
            conn = snowflake.connector.connect(**conn_params)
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
                        key: SnowflakeLoader._serialize_value(value)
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

        except snowflake.connector.Error as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            logging.error("Snowflake query execution error: %s", e)
            raise SnowflakeQueryError(f"Snowflake query execution error: {str(e)}") from e
        except Exception as e:
            # 出错时回滚
            if 'conn' in locals():
                conn.rollback()
                cursor.close()
                conn.close()
            logging.error("Error executing SQL query: %s", e)
            raise SnowflakeQueryError(f"Error executing SQL query: {str(e)}") from e
