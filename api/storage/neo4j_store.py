"""QueryWeaver-NG 图形存储层的 Neo4j 适配器。

包装异步 Neo4j 驱动，并暴露上层所需的 schema 图操作（约束创建、按图作用域的
读写、删除）。所有查询均为参数化，并按 ``graph_id`` 作用域以实现多租户 (S3)。
"""

import logging
from typing import Any, Optional

from neo4j import AsyncGraphDatabase
from neo4j.exceptions import Neo4jError

from api.config import Config

log = logging.getLogger(__name__)


class Neo4jStore:
    """作用域限定到单个实例/数据库的异步 Neo4j 适配器。

    Neo4j Community 版只暴露单个数据库，因此多租户通过给每个 schema 节点加上
    ``graph_id`` 属性以及 Community 可用的复合 ``IS UNIQUE`` 约束来实现——
    而不是使用独立的数据库。
    """

    def __init__(
        self,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        max_pool_size: Optional[int] = None,
    ) -> None:
        self.uri = uri or Config.NEO4J_URI
        self.user = user or Config.NEO4J_USER
        self.password = password or Config.NEO4J_PASSWORD
        self.driver = AsyncGraphDatabase.driver(
            self.uri,
            auth=(self.user, self.password),
            max_connection_pool_size=max_pool_size or Config.NEO4J_MAX_POOL_SIZE,
        )

    async def verify(self) -> None:
        """检查连通性；失败时抛异常。"""
        await self.driver.verify_connectivity()

    async def close(self) -> None:
        """关闭驱动（幂等）。"""
        await self.driver.close()

    async def run(self, cypher: str, **params: Any) -> list[dict]:
        """运行 Cypher 查询并以字典列表形式返回记录。"""
        records, _summary, _keys = await self.driver.execute_query(cypher, **params)
        return [record.data() for record in records]

    async def ensure_constraints(self) -> None:
        """创建 schema 图约束（幂等，启动时运行一次）。"""
        statements = [
            "CREATE CONSTRAINT db_node_key IF NOT EXISTS "
            "FOR (d:Database) REQUIRE (d.graph_id) IS UNIQUE",
            "CREATE CONSTRAINT table_node_key IF NOT EXISTS "
            "FOR (t:Table) REQUIRE (t.graph_id, t.name) IS UNIQUE",
            "CREATE CONSTRAINT col_node_key IF NOT EXISTS "
            "FOR (c:Column) REQUIRE (c.graph_id, c.table_name, c.name) IS UNIQUE",
            # 指标知识层（见 docs/11-metrics-layer.md）
            "CREATE CONSTRAINT metric_node_key IF NOT EXISTS "
            "FOR (m:Metric) REQUIRE (m.graph_id, m.name) IS UNIQUE",
            "CREATE CONSTRAINT caliber_node_key IF NOT EXISTS "
            "FOR (c:MetricCaliber) REQUIRE (c.graph_id, c.metric_name, c.name) IS UNIQUE",
            "CREATE CONSTRAINT metric_import_node_key IF NOT EXISTS "
            "FOR (i:MetricImport) REQUIRE (i.graph_id, i.import_id) IS UNIQUE",
            "CREATE CONSTRAINT query_history_id IF NOT EXISTS "
            "FOR (h:QueryHistory) REQUIRE (h.history_id) IS UNIQUE",
        ]
        for statement in statements:
            try:
                await self.run(statement)
            except Neo4jError as exc:  # pragma: no cover - depends on driver version
                log.warning("Constraint statement failed (may already exist): %s", exc)

    # ------------------------------------------------------------------
    # 按图作用域的生命周期
    # ------------------------------------------------------------------

    async def delete_schema(self, graph_id: str) -> None:
        """仅移除某个图作用域内的 Database/Table/Column 节点。"""
        await self.run(
            """
            MATCH (n)
            WHERE (n:Database OR n:Table OR n:Column) AND n.graph_id = $graph_id
            DETACH DELETE n
            """,
            graph_id=graph_id,
        )

    async def delete_graph(
        self, graph_id: str, memory_group_id: Optional[str] = None,
    ) -> None:
        """移除某个数据库的 schema、指标以及可选的长期记忆。"""
        await self.run(
            """
            MATCH (n)
            WHERE (
                (n:Database OR n:Table OR n:Column OR n:Metric OR n:MetricCaliber OR n:MetricImport)
                AND n.graph_id = $graph_id
            ) OR (
                $memory_group_id IS NOT NULL AND n.group_id = $memory_group_id
            )
            DETACH DELETE n
            """,
            graph_id=graph_id,
            memory_group_id=memory_group_id,
        )

    async def list_graph_ids(self) -> list[str]:
        """返回 schema 图中存在的不同 ``graph_id`` 值。"""
        records = await self.run(
            "MATCH (d:Database) WHERE d.graph_id IS NOT NULL "
            "RETURN DISTINCT d.graph_id AS graph_id ORDER BY graph_id"
        )
        return [r["graph_id"] for r in records]

    async def database_exists(self, graph_id: str) -> bool:
        """若该图存在 Database 节点则返回 True。"""
        records = await self.run(
            "MATCH (d:Database {graph_id: $graph_id}) RETURN d LIMIT 1",
            graph_id=graph_id,
        )
        return bool(records)
