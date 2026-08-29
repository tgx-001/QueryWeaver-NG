"""text2sql 流式与 SDK（同步）路径的共享逻辑。

本模块包含从 ``text2sql.py``（规范来源）中提取的纯函数和常量，
使得流式 API 与 SDK 非流式路径保持一致。
"""

import asyncio
import contextvars
import logging
import os
import re
from typing import Any, Optional, Type

import sqlglot

from api.agents import ResponseFormatterAgent
from api.config import Config
from api.core.db_resolver import resolve_stores
from api.core.errors import InvalidArgumentError
from api.loaders.postgres_loader import PostgresLoader
from api.loaders.mysql_loader import MySQLLoader
from api.loaders.base_loader import BaseLoader
from api.sql_utils import SQLIdentifierQuoter, DatabaseSpecificQuoter

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 流式路由用来在网络上划分 JSON 消息的分隔符。
# 放在这里是为了让任何拼装流式载荷的调用方都使用这唯一可信来源，
# 而不是重新定义一个。
MESSAGE_DELIMITER = "|||FALKORDB_MESSAGE_BOUNDARY|||"

GENERAL_PREFIX = os.getenv("GENERAL_PREFIX")

# 破坏性操作的动词 → 面向用户的描述。用于
# 确认消息构建器，并作为 ``DESTRUCTIVE_OPS``（具名破坏性动词的集合）暴露。
# 检测本身是基于 AST 的（见 ``detect_destructive_operation``），
# 因此这个映射只需要我们希望提供友好描述的动词；任何其他变更仍会触发
# 确认提示，只是使用通用描述。
_DESTRUCTIVE_VERBS = {
    'INSERT': 'Add new data to the database',
    'REPLACE': 'Replace data in the database (deletes conflicting rows, then inserts)',
    'UPDATE': 'Modify existing data in the database',
    'DELETE': '**PERMANENTLY DELETE** data from the database',
    'DROP': '**PERMANENTLY DELETE** entire tables or database objects',
    'CREATE': 'Create new tables or database objects',
    'ALTER': 'Modify the structure of existing tables',
    'TRUNCATE': '**PERMANENTLY DELETE ALL DATA** from specified tables',
    'MERGE': 'Insert, update, or delete rows in the database',
    'GRANT': 'Change database access privileges',
    'REVOKE': 'Change database access privileges',
    'COPY': 'Bulk-load data into the database',
}

DESTRUCTIVE_OPS = frozenset(_DESTRUCTIVE_VERBS)

# 基于 ContextVar 作用域的任务收集器。SDK 代码在 query/execute 调用期间
# 设置它，使得 ``save_memory_background``（即发即忘）能够在
# ``QueryWeaver.close()`` 时被 await。在服务器上下文中未设置，因为那里
# 事件循环的生命周期长于查询，任务自然会排空。
background_tasks_var: contextvars.ContextVar[Optional[set]] = (
    contextvars.ContextVar("queryweaver_background_tasks", default=None)
)

# ---------------------------------------------------------------------------
# 图辅助函数
# ---------------------------------------------------------------------------


def graph_name(user_id: str, graph_id: str) -> str:
    """返回命名空间化的图名称。

    应用与原始 ``text2sql.py`` 中 ``_graph_name`` 相同的校验：
    去除空白、截断到 200 字符、拒绝空值、对通用/演示图跳过前缀。

    Raises:
        InvalidArgumentError: 当去掉空白后的 *graph_id* 为空时。
    """
    graph_id = graph_id.strip()[:200]
    if not graph_id:
        # 非法输入是 400，而不是 404 —— 多个调用方在 HTTP 层把
        # InvalidArgumentError 映射为 400。
        raise InvalidArgumentError(
            "Invalid graph_id, must be a non-empty string up to 200 characters."
        )

    if GENERAL_PREFIX and graph_id.startswith(GENERAL_PREFIX):
        return graph_id

    return f"{user_id}_{graph_id}"


def is_general_graph(graph_id: str) -> bool:
    """当 *graph_id* 属于演示/通用图时返回 ``True``。"""
    return bool(GENERAL_PREFIX and graph_id.startswith(GENERAL_PREFIX))


async def resolve_graph_name(user_id: str, graph_id: str, db=None) -> str:
    """解析客户端图名，并在私有图与演示图重名时优先选择私有图。

    ``GENERAL_PREFIX`` 是名称约定，而不是租户归属的可靠证据。用户完全可能
    连接一个恰好叫 ``chinook``（或以配置前缀开头）的真实数据库。旧实现仅按
    字符串前缀判断，因而会跳过用户命名空间并查询不存在/错误的公共图。

    普通名称无需访问存储；只有名称命中演示前缀时才检查同名私有图。若私有
    图存在则返回它，否则保留原有公共演示图行为。存储检查异常时采用私有图
    这一隔离更严格的安全默认值。
    """
    graph_id = graph_id.strip()[:200]
    if not graph_id:
        raise InvalidArgumentError(
            "Invalid graph_id, must be a non-empty string up to 200 characters."
        )

    private_name = f"{user_id}_{graph_id}"
    if not is_general_graph(graph_id):
        return private_name

    try:
        if await resolve_stores(db).neo4j.database_exists(private_name):
            return private_name
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.warning(
            "Unable to disambiguate demo graph name; preferring private scope (%s)",
            type(exc).__name__,
        )
        return private_name

    return graph_id


# ---------------------------------------------------------------------------
# 数据库类型检测
# ---------------------------------------------------------------------------


def get_database_type_and_loader(
    db_url: str,
    *,
    sdk_only: bool = False,
) -> tuple[Optional[str], Optional[Type[BaseLoader]]]:
    """根据 *db_url* 确定数据库类型并返回 loader 类。

    执行空值检查、不区分大小写的匹配，并在服务器路径上为向后兼容
    默认使用 PostgreSQL。

    当 ``sdk_only`` 为 True 时，对需要 ``[server]`` 额外依赖的厂商
    （snowflake）或未知的 URL scheme 抛出 ``InvalidArgumentError``，
    这样 SDK 调用方得到的是清晰的错误，而不是延迟出现的 ``ImportError``。
    """
    if not db_url or db_url == "No URL available for this database.":
        return None, None

    db_url_lower = db_url.lower()

    if db_url_lower.startswith('postgresql://') or db_url_lower.startswith('postgres://'):
        return 'postgresql', PostgresLoader
    if db_url_lower.startswith('mysql://'):
        return 'mysql', MySQLLoader
    if db_url_lower.startswith('snowflake://'):
        if sdk_only:
            raise InvalidArgumentError(
                "Snowflake requires the [server] extra: "
                "pip install queryweaver[server]"
            )
        # 延迟导入：snowflake-connector-python 位于 [server] 额外依赖中，
        # 不包含在核心 SDK 安装内。
        # pylint: disable=import-outside-toplevel
        from api.loaders.snowflake_loader import SnowflakeLoader
        return 'snowflake', SnowflakeLoader

    if sdk_only:
        raise InvalidArgumentError(
            "Invalid database URL format. Must be PostgreSQL or MySQL."
        )
    # 服务器路径保留历史默认的 Postgres-PostgreSQL 回退。
    return 'postgresql', PostgresLoader


def validate_custom_model(custom_model: Optional[str]) -> None:
    """校验 OpenAI-compatible 端点接收的原始模型名称。

    Raises:
        InvalidArgumentError: 当格式错误或厂商不受支持时。
    """
    if not custom_model:
        return
    if not isinstance(custom_model, str) or not custom_model.strip():
        raise InvalidArgumentError(
            "Invalid model name. Expected a non-empty OpenAI-compatible model ID."
        )
    if len(custom_model) > 200 or any(char in custom_model for char in "\r\n\t"):
        raise InvalidArgumentError(
            "Invalid model name. Control characters are not allowed."
        )


# ---------------------------------------------------------------------------
# 输入净化
# ---------------------------------------------------------------------------


def sanitize_query(query: str) -> str:
    """净化 *query* 以便安全使用 —— 去除换行并截断到 500 字符。"""
    return query.replace('\n', ' ').replace('\r', ' ')[:500]


def sanitize_log_input(value: str) -> str:
    """净化 *value* 以便安全记录日志 —— 去除换行、回车和制表符。"""
    if not isinstance(value, str):
        value = str(value)
    return value.replace('\n', ' ').replace('\r', ' ').replace('\t', ' ')


def truncate_for_log(query: str, max_length: int = 200) -> str:
    """截断 *query* 以生成简洁的日志消息（SDK 路径）。"""
    if len(query) > max_length:
        return query[:max_length] + "..."
    return query


# ---------------------------------------------------------------------------
# SQL 分析辅助函数
# ---------------------------------------------------------------------------


# 内部 db_type → sqlglot 方言。未知/空类型解析为不区分方言。
_DIALECT_BY_DB_TYPE = {
    "postgresql": "postgres",
    "postgres": "postgres",
    "mysql": "mysql",
    "snowflake": "snowflake",
}

# 表示写操作、DDL、权限变更、批量加载或 ``SELECT ... INTO`` 的
# sqlglot 表达式类名。当这类节点出现在解析树的任何位置时——包括
# 嵌在原本只读根节点下的 CTE 或子查询中（数据修改型 CTE）——
# 都会使该语句被判定为破坏性。
_DESTRUCTIVE_EXP_NAMES = frozenset({
    "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter",
    "AlterTable", "TruncateTable", "Truncate", "Copy", "Grant", "Revoke",
    "Into", "Comment",
})

# 只读的根表达式类名。检测是"防呆关闭"（FAIL-CLOSED）的：只有当
# 一条被解析的语句的根属于其中之一 且 它不包含任何嵌套的变更节点时，
# 才被视为非破坏性。任何其他根——写/DDL、泛化的 ``Command``、
# 或 sqlglot 建模为意外节点的语句（例如 ``RESET``/``SHUTDOWN`` 的
# ``Alias``/``Column``、``UNDROP`` 的 ``Undrop``）——
# 都被视为破坏性。``Set`` 被有意排除，因此 ``SET GLOBAL``/``SET PERSIST``
# 无法漏网；Text2SQL agents 不会为数据问题生成裸的 ``SET``。
_READONLY_ROOT_NAMES = frozenset({
    "Select", "Union", "Intersect", "Except", "Values", "Show", "Describe",
})

# sqlglot 表达式类名 → 用于确认消息的简短动词。
_EXP_NAME_TO_VERB = {
    "Insert": "INSERT", "Update": "UPDATE", "Delete": "DELETE", "Merge": "MERGE",
    "Drop": "DROP", "Create": "CREATE", "Alter": "ALTER", "AlterTable": "ALTER",
    "TruncateTable": "TRUNCATE", "Truncate": "TRUNCATE", "Copy": "COPY",
    "Grant": "GRANT", "Revoke": "REVOKE", "Into": "SELECT ... INTO",
}

# 当语句是破坏性的但无法指定具体动词时（不可解析，或根节点不透明/意外），
# 作为 ``sql_type`` 报告。
_UNKNOWN_DESTRUCTIVE_TYPE = "UNKNOWN"

# MySQL/MariaDB 的可执行注释标记（``/*! ...``、``/*M! ...``）。服务器
# 会运行其中的载荷，但 sqlglot 把它当作普通注释丢弃。基于注释/字符串
# 盲替换的文本改写无法安全地暴露它（标记可能藏在字符串字面量中，
# 并与无关的 ``*/`` 错误配对），因此对于 MySQL，我们仅在标记一出现时
# 就按失败安全处理。
_EXECUTABLE_COMMENT_MARKER = re.compile(r"/\*M?!")


def _sqlglot_dialect(db_type: Optional[str]) -> Optional[str]:
    """将内部 ``db_type`` 映射为 sqlglot 方言名称（或 None）。"""
    if not db_type:
        return None
    return _DIALECT_BY_DB_TYPE.get(db_type.strip().lower())


def _root_destructive_verb(statement: Any, root_name: str) -> str:
    """为破坏性（非只读）语句的根命名操作。"""
    if root_name in _EXP_NAME_TO_VERB:
        return _EXP_NAME_TO_VERB[root_name]
    if root_name == "Command" and statement.this:
        return str(statement.this).strip().upper() or _UNKNOWN_DESTRUCTIVE_TYPE
    return _UNKNOWN_DESTRUCTIVE_TYPE


def _parse_statements_or_none(sql_query: str, dialect: Optional[str]) -> Optional[list]:
    """将 *sql_query* 解析为 sqlglot 语句列表。

    当语句必须在未检查的情况下被当作破坏性处理时返回 ``None``：
    存在 MySQL 可执行注释标记（sqlglot 会静默丢弃其由服务器执行的载荷），
    或 SQL 完全无法解析。
    """
    if dialect in (None, "mysql") and _EXECUTABLE_COMMENT_MARKER.search(sql_query):
        return None
    sqlglot_logger = logging.getLogger("sqlglot")
    previous_level = sqlglot_logger.level
    # 仅为我们的解析静默 sqlglot 那些预期中的 "unsupported syntax" 警告，
    # 而不要在导入阶段全局修改 "sqlglot" logger。
    sqlglot_logger.setLevel(logging.ERROR)
    try:
        return [stmt for stmt in sqlglot.parse(sql_query, read=dialect) if stmt is not None]
    except Exception:  # pylint: disable=broad-exception-caught
        return None
    finally:
        sqlglot_logger.setLevel(previous_level)


def detect_destructive_operation(
    sql_query: Optional[str], db_type: Optional[str] = None
) -> tuple[str, bool]:
    """返回 SQL 语句的 ``(sql_type, is_destructive)``。

    使用 sqlglot（当给出 *db_type* 时按方言解析）解析 *sql_query*，并按
    "防呆关闭"分类：只有当语句可解析、每个语句的根都是已知的只读类型
    （SELECT / 集合操作 / VALUES / SHOW / DESCRIBE）、且没有嵌套节点是
    写/DDL/权限/批量操作时，才判定为非破坏性。其余一切——写和 DDL
    （包括数据修改型 CTE、``SELECT ... INTO``、``MERGE``、``REPLACE``、
    ``GRANT``/``REVOKE``、``COPY``/``LOAD``、``RENAME``、``CALL``、``DO``）、
    堆叠语句、泛化解析出的命令（``RESET``、``SHUTDOWN``、``UNDROP``、...）、
    MySQL 可执行注释、以及任何 sqlglot 无法解析的内容——
    都被视为破坏性，因此无法绕过确认提示或演示图的只读守卫。
    报告出的 ``sql_type`` 在已知时命名该操作。

    注意：一个带副作用但形如只读的例程（例如 ``SELECT setval(...)`` /
    ``SELECT my_mutating_func()``）仅凭 SQL 形态无法与纯只读区分，
    这里不会捕获；应通过数据库层的只读事务/凭据来强制约束。
    """
    if not sql_query or not sql_query.strip():
        return "", False
    statements = _parse_statements_or_none(sql_query, _sqlglot_dialect(db_type))
    if statements is None:
        # 可执行注释或不可解析 → 无法证明只读 → 需要确认。
        return _UNKNOWN_DESTRUCTIVE_TYPE, True
    if not statements:
        return "", False
    for statement in statements:
        root_name = type(statement).__name__
        if root_name not in _READONLY_ROOT_NAMES:
            return _root_destructive_verb(statement, root_name), True
        for node in statement.walk():
            node = node[0] if isinstance(node, tuple) else node
            name = type(node).__name__
            if name in _DESTRUCTIVE_EXP_NAMES:
                return _EXP_NAME_TO_VERB.get(name, name.upper()), True
    return type(statements[0]).__name__.upper(), False


def auto_quote_sql_identifiers(
    sql_query: str,
    known_tables: set,
    db_type: Optional[str],
) -> tuple[str, bool]:
    """为包含特殊字符的表名自动添加引号。

    返回 ``(sanitized_sql, was_modified)``。
    """
    quote_char = DatabaseSpecificQuoter.get_quote_char(db_type or 'postgresql')
    return SQLIdentifierQuoter.auto_quote_identifiers(
        sql_query,
        known_tables,
        quote_char,
        SQLIdentifierQuoter.reserved_identifiers(db_type),
    )


def check_schema_modification(
    sql_query: str,
    loader_class: Type[BaseLoader],
) -> tuple[bool, str]:
    """围绕 ``loader_class.is_schema_modifying_query()`` 的薄封装。

    返回 ``(is_schema_modifying, operation_type)``。
    """
    return loader_class.is_schema_modifying_query(sql_query)


# ---------------------------------------------------------------------------
# 会话数据处理与截断
# ---------------------------------------------------------------------------


def validate_and_truncate_chat(
    chat_data,
) -> tuple[list, Optional[list], Optional[str], bool]:
    """校验 *chat_data* 并将历史记录截断到 ``Config.SHORT_MEMORY_LENGTH``。

    使用 ``getattr`` 进行安全的属性访问（同时适用于 Pydantic
    模型和普通对象）。

    Returns:
        ``(queries_history, result_history, instructions, use_user_rules)``

    Raises:
        InvalidArgumentError: 当会话数据无效或为空时。
    """
    queries_history = getattr(chat_data, 'chat', None)
    result_history = getattr(chat_data, 'result', None)
    instructions = getattr(chat_data, 'instructions', None)
    use_user_rules = getattr(chat_data, 'use_user_rules', True)

    if not queries_history or not isinstance(queries_history, list):
        raise InvalidArgumentError("Invalid or missing chat history")

    if len(queries_history) == 0:
        raise InvalidArgumentError("Empty chat history")

    # 截断到配置的窗口大小
    if len(queries_history) > Config.SHORT_MEMORY_LENGTH:
        queries_history = queries_history[-Config.SHORT_MEMORY_LENGTH:]
        if result_history and len(result_history) > 0:
            max_results = Config.SHORT_MEMORY_LENGTH - 1
            if max_results > 0:
                result_history = result_history[-max_results:]
            else:
                result_history = []

    return queries_history, result_history, instructions, use_user_rules


# ---------------------------------------------------------------------------
# run_query / run_confirmed 使用的管道辅助函数
# ---------------------------------------------------------------------------


async def quote_identifiers_from_graph(
    sql_query: str,
    graph_id: str,
    db_type: Optional[str],
    db=None,
    known_tables: Optional[set] = None,
) -> tuple[str, bool]:
    """使用存储在 Neo4j 中的 Table 列表自动为 SQL 标识符添加引号。

    如果提供了 *known_tables*，直接使用它；否则从图中查询当前的 Table
    名称。返回 ``(sql, was_modified)``。
    """
    if known_tables is None:
        stores = resolve_stores(db)
        try:
            tables_res = await stores.neo4j.run(
                "MATCH (t:Table {graph_id: $graph_id}) RETURN t.name AS name",
                graph_id=graph_id,
            )
            known_tables = {row["name"] for row in tables_res} if tables_res else set()
        except Exception:  # pylint: disable=broad-exception-caught
            known_tables = set()

    return auto_quote_sql_identifiers(sql_query, known_tables, db_type)


async def format_ai_response(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    queries_history: list,
    result_history: Optional[list],
    sql_query: str,
    query_results: list,
    db_description: str,
    custom_api_key: Optional[str] = None,
    custom_model: Optional[str] = None,
) -> str:
    """为 *query_results* 构建人类可读的 AI 响应。"""
    agent = ResponseFormatterAgent(
        queries_history, result_history, custom_api_key, custom_model,
    )
    return await agent.format_response(
        user_query=queries_history[-1] if queries_history else "",
        sql_query=sql_query,
        query_results=query_results,
        db_description=db_description,
    )


def build_destructive_confirmation_message(sql_type: str, sql_query: str) -> str:
    """返回针对破坏性操作展示的富格式确认提示。

    同时用于流式确认事件和同步的 ``QueryResult``，
    因此无论何种传输方式，用户都会看到相同的警告文案。
    """
    description = _DESTRUCTIVE_VERBS.get(sql_type, "Modify the database")
    return (
        "⚠️ DESTRUCTIVE OPERATION DETECTED ⚠️\n\n"
        f"The generated SQL query will perform a **{sql_type}** operation:\n\n"
        f"SQL:\n{sql_query}\n\n"
        f"What this will do:\n• {description}\n\n"
        "⚠️ WARNING: This operation will make changes to your database and "
        "may be irreversible."
    )


def save_memory_background(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    memory_tool: Any,
    question: str,
    sql_query: str,
    success: bool,
    error: str,
    full_response: Optional[dict] = None,
    chat_histories: Optional[list] = None,
    task_sink: Optional[set] = None,
) -> None:
    """为给定查询调度即发即忘的内存持久化。

    立即返回；任务在后台运行，带有各自的错误日志回调，
    因此保存失败也绝不会阻塞响应。

    当给定 ``task_sink`` 时，每个被调度的任务都会被加入其中，并在
    完成后自动移除。SDK 使用它，使 ``QueryWeaver.close()`` 能在断开
    连接池之前 await 仍在进行的内存写入。
    """

    sink = task_sink if task_sink is not None else background_tasks_var.get()

    def _track(task):
        if sink is None:
            return
        sink.add(task)
        task.add_done_callback(sink.discard)

    def _log_done(label: str):
        # 完成回调不能在已取消的任务上调用 ``t.exception()`` ——
        # 那会抛出 CancelledError，并在日志中表现为令人困惑的
        # "exception in callback" 一行，在关闭时极具误导性。
        def _cb(task):
            if task.cancelled():
                return
            exc = task.exception()
            if exc is not None:
                logging.error("%s failed: %s", label, exc)  # nosemgrep
            else:
                logging.info("%s completed successfully", label)
        return _cb

    save_query_task = asyncio.create_task(
        memory_tool.save_query_memory(
            query=question,
            sql_query=sql_query,
            success=success,
            error=error,
        )
    )
    _track(save_query_task)
    save_query_task.add_done_callback(_log_done("Query memory save"))

    if full_response is not None and chat_histories is not None:
        save_task = asyncio.create_task(
            memory_tool.add_new_memory(full_response, chat_histories)
        )
        _track(save_task)
        save_task.add_done_callback(_log_done("Memory save"))

    clean_task = asyncio.create_task(memory_tool.clean_memory())
    _track(clean_task)
    clean_task.add_done_callback(_log_done("Memory cleanup"))
