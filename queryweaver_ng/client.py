"""QueryWeaver-NG SDK — 非流式 Python 客户端（M7）。

将核心流水线的异步生成器封装成可直接 ``await`` 并返回数据类的普通方法。
每个实例都持有自己的 ``Stores`` 句柄（Neo4j + Chroma），并将其注入核心函数，
因此不存在共享的全局状态。
"""

# pylint: disable=import-outside-toplevel
import asyncio
from contextlib import contextmanager
from typing import Optional, Union

from queryweaver_ng.connection import StoresConnection
from queryweaver_ng.models import (
    DatabaseConnection,
    QueryRequest,
    QueryResult,
    RefreshResult,
    SchemaResult,
)


class QueryWeaver:
    """用于 Text2SQL（Neo4j 图 + Chroma 向量）的 Python SDK。"""

    def __init__(
        self,
        neo4j_uri: Optional[str] = None,
        neo4j_user: Optional[str] = None,
        neo4j_password: Optional[str] = None,
        chroma_mode: Optional[str] = None,
        chroma_path: Optional[str] = None,
        user_id: str = "default",
    ):
        self._user_id = user_id
        self._connection = StoresConnection(
            neo4j_uri=neo4j_uri,
            neo4j_user=neo4j_user,
            neo4j_password=neo4j_password,
            chroma_mode=chroma_mode,
            chroma_path=chroma_path,
        )
        self._pending_tasks: set = set()

    @property
    def _db(self):
        return self._connection.db

    @contextmanager
    def _bind_task_sink(self):
        from api.core.pipeline import background_tasks_var
        token = background_tasks_var.set(self._pending_tasks)
        try:
            yield
        finally:
            background_tasks_var.reset(token)

    @property
    def user_id(self) -> str:
        return self._user_id

    async def connect_database(self, db_url: str) -> DatabaseConnection:
        """连接 SQL 数据库，并将其 schema 加载到两个存储中。"""
        from api.core.schema_loader import load_database_sync
        return await load_database_sync(db_url, self._user_id, db=self._db)

    async def query(self, database: str, question: Union[str, QueryRequest]) -> QueryResult:
        """将自然语言转换为 SQL 并执行（非流式）。"""
        from api.core.text2sql import ChatRequest, collect_result, run_query

        if isinstance(question, str):
            if not question or not question.strip():
                raise ValueError("Question cannot be empty")
            request = QueryRequest(question=question)
        else:
            request = question
            if not request.question or not request.question.strip():
                raise ValueError("Question cannot be empty")

        history = list(request.chat_history or [])
        history.append(request.question)

        chat_data = ChatRequest(
            chat=history,
            result=request.result_history,
            instructions=request.instructions,
            use_user_rules=request.use_user_rules,
            use_memory=request.use_memory,
            custom_api_key=request.custom_api_key,
            custom_model=request.custom_model,
            request_id=request.request_id,
            conversation_id=request.conversation_id,
        )

        with self._bind_task_sink():
            return await collect_result(
                run_query(self._user_id, database, chat_data, db=self._db)
            )

    async def get_schema(self, database: str) -> SchemaResult:
        """获取已连接数据库的 schema（节点 + 链接）。"""
        from api.core.text2sql import get_schema as _get_schema
        schema = await _get_schema(self._user_id, database, db=self._db)
        return SchemaResult(nodes=schema.get("nodes", []), links=schema.get("links", []))

    async def list_databases(self) -> list[str]:
        """列出当前用户可用的所有数据库。"""
        from api.core.schema_loader import list_databases as _list_databases
        from api.core.pipeline import GENERAL_PREFIX
        return await _list_databases(self._user_id, GENERAL_PREFIX, db=self._db)

    async def delete_database(self, database: str) -> bool:
        """从两个存储中删除某个数据库的 schema（不会删除源数据库）。"""
        from api.core.text2sql import delete_database as _delete_database
        result = await _delete_database(self._user_id, database, db=self._db)
        return result.get("success", False)

    async def refresh_schema(self, database: str) -> RefreshResult:
        """重新探查源数据库并重建 schema。"""
        from api.core.text2sql import refresh_schema_for_sdk
        return await refresh_schema_for_sdk(self._user_id, database, db=self._db)

    async def execute_confirmed(
        self,
        database: str,
        sql_query: str,
        chat_history: Optional[list[str]] = None,
        custom_api_key: Optional[str] = None,
        custom_model: Optional[str] = None,
    ) -> QueryResult:
        """执行一条用户确认过的破坏性 SQL 操作。"""
        from api.core.text2sql import ConfirmRequest, collect_result, run_confirmed

        confirm_data = ConfirmRequest(
            sql_query=sql_query,
            confirmation="CONFIRM",
            chat=chat_history or [],
            custom_api_key=custom_api_key,
            custom_model=custom_model,
        )
        with self._bind_task_sink():
            return await collect_result(
                run_confirmed(self._user_id, database, confirm_data, db=self._db)
            )

    async def close(self) -> None:
        """等待进行中的内存写入完成，然后关闭双存储句柄。"""
        while self._pending_tasks:
            tasks = list(self._pending_tasks)
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._connection.close()

    async def __aenter__(self) -> "QueryWeaver":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()
