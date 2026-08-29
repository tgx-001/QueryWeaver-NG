"""QueryWeaver-NG 的内存系统 (docs/07-memory-system.md)。

存储拆分 (S1/S2)：
- 长期知识图谱 → 使用 ``Neo4jDriver`` 的 Graphiti（其内部的混合检索向量
  保持在 Neo4j 内，属于框架内部）。
- 查询记忆 → Chroma ``qw_query_memories``（使用确定性的内容哈希 id，
  metadata 携带 sql/success/error/timestamp）。

注意（M4 冒烟测试）：``Neo4jDriver`` 的确切构造参数与所安装的
graphiti-core 版本绑定。请对照 ``graphiti_core.driver.neo4j_driver`` 校验，
并在生产环境启用内存前运行连通性冒烟测试（见 docs/07-memory-system.md）。
"""

import asyncio
import hashlib
import inspect
import logging
import os
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from graphiti_core import Graphiti
from graphiti_core.driver.neo4j_driver import Neo4jDriver
from graphiti_core.nodes import EpisodeType
from graphiti_core.llm_client import LLMConfig
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
from graphiti_core.embedder import EmbedderClient
from graphiti_core.cross_encoder.client import CrossEncoderClient

from api.config import Config
from api.memory.scope import memory_group_id, query_memory_filter

log = logging.getLogger(__name__)


def _accepts_parameter(callable_obj, parameter: str) -> bool:
    """安全地检查各固定小版本上可选的 Graphiti API。"""
    try:
        return parameter in inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False


class MemoryTool:
    """内存管理工具（Graphiti 知识图谱 + Chroma 查询内存）。"""

    def __init__(self, user_id: str, graph_id: str, stores):
        self.user_id = user_id
        self.graph_id = graph_id
        self.stores = stores
        self.memory_group_id = memory_group_id(user_id, graph_id)

        # Graphiti 客户端使用自身的 Neo4j 驱动 (S1)。构造参数
        # 随版本而异——见模块 docstring / docs 07 §7.3。
        self.memory_db_name = f"{user_id}-memory"
        try:
            neo4j_driver = Neo4jDriver(
                uri=Config.NEO4J_URI,
                user=Config.NEO4J_USER,
                password=Config.NEO4J_PASSWORD,
            )
            self.graphiti_client = create_graphiti_client(neo4j_driver)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Graphiti/Neo4jDriver init failed (%s); memory disabled", exc)
            self.graphiti_client = None

        self.memory_enabled = self.graphiti_client is not None

    async def _ensure_entity_nodes(self, user_id: str, database_name: str) -> bool:
        """确保 User/Database 实体节点及 HAS_DATABASE 关系存在（参数化）。"""
        if self.graphiti_client is None:
            return False
        driver = self.graphiti_client.driver

        user_node_name = str(user_id)
        database_node_name = f"Database {database_name}"

        for node_name, summary in (
            (user_node_name, "The User is using QueryWeaver-NG"),
            (database_node_name, f"Database {database_name} available for querying by user {user_id}"),
        ):
            check = await driver.execute_query(
                "MATCH (n:Entity {name: $name, group_id: $group_id}) "
                "RETURN n.uuid AS uuid LIMIT 1",
                name=node_name,
                group_id=self.memory_group_id,
            )
            records = check[0] if isinstance(check, tuple) else check
            if not records:
                node_data = {
                    "uuid": str(uuid.uuid4()),
                    "name": node_name,
                    "group_id": self.memory_group_id,
                    "created_at": datetime.now().isoformat(),
                    "summary": summary,
                }
                await driver.execute_query(
                    "MERGE (n:Entity {uuid: $uuid}) "
                    "SET n.name = $name, n.group_id = $group_id, "
                    "    n.created_at = $created_at, n.summary = $summary",
                    **node_data,
                )

        try:
            await driver.execute_query(
                "MATCH (u:Entity {name: $user_name, group_id: $group_id}) "
                "MATCH (d:Entity {name: $db_name, group_id: $group_id}) "
                "MERGE (u)-[:HAS_DATABASE]->(d)",
                user_name=user_node_name,
                db_name=database_node_name,
                group_id=self.memory_group_id,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("HAS_DATABASE creation failed: %s", exc)
        return True

    @classmethod
    async def create(cls, user_id: str, graph_id: str, stores) -> "MemoryTool":
        """构造并初始化工具的异步工厂方法。"""
        # Graphiti/Neo4jDriver 构造过程会探测并准备索引；某些版本在构造器内
        # 执行同步工作。放入 worker 线程，确保它不能冻结 Text2SQL 事件循环。
        self = await asyncio.to_thread(cls, user_id, graph_id, stores)
        if not self.memory_enabled:
            return self
        await self._ensure_entity_nodes(user_id, graph_id)
        await stores.chroma.get_or_create_collection(Config.CHROMA_QUERY_MEMORIES_COLLECTION)
        return self

    # ------------------------------------------------------------------
    # 存储（写入）
    # ------------------------------------------------------------------

    async def save_query_memory(
        self, query: str, sql_query: str, success: bool, error: Optional[str] = None
    ) -> bool:
        """将查询内存持久化到 Chroma（见 docs/07-memory-system.md）。

        使用确定性的内容哈希 id，意味着相同的（问题, SQL）组合会覆盖
        其先前记录（刷新时间戳），这与 QueryWeaver 的“存在即跳过”行为不同。
        """
        if not self.memory_enabled:
            return False
        try:
            embedding = await asyncio.to_thread(Config.EMBEDDING_MODEL.embed, query)
            doc_id = hashlib.sha256(
                f"{self.user_id}\x00{self.graph_id}\x00{query}\x00{sql_query}".encode()
            ).hexdigest()[:32]
            await self.stores.chroma.upsert(
                Config.CHROMA_QUERY_MEMORIES_COLLECTION,
                ids=[doc_id],
                embeddings=[embedding[0]],
                documents=[query],
                metadatas=[{
                    "graph_id": self.graph_id,
                    "user_id": self.user_id,
                    "sql_query": sql_query,
                    "success": success,
                    "error": error or "",
                    "timestamp": int(time.time()),
                }],
            )
            return True
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("save_query_memory failed: %s", exc)
            return False

    async def add_new_memory(
        self, conversation: Dict[str, Any], history: Tuple[List[str], List[str]]
    ) -> bool:
        """将对话摘要写入 Graphiti episode + 更新用户画像。"""
        if not self.memory_enabled:
            return False
        analysis = await self.summarize_conversation(conversation, history)
        database_summary = analysis.get("database_summary", "")
        try:
            episode_kwargs = dict(
                name=f"Database_Facts_{self.user_id}_{self.graph_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                episode_body=f"Database {self.graph_id}:\n{database_summary}",
                source=EpisodeType.message,
                reference_time=datetime.now(),
                source_description=(
                    f"Graph-oriented facts about Database: {self.graph_id} "
                    f"from User: {self.user_id} interaction"
                ),
            )
            if not _accepts_parameter(self.graphiti_client.add_episode, "group_id"):
                log.error("Graphiti add_episode lacks group_id; refusing unscoped memory write")
                return False
            episode_kwargs["group_id"] = self.memory_group_id
            add_episode_task = self.graphiti_client.add_episode(**episode_kwargs)
            update_user_task = self.update_user_information(conversation, history)
            await asyncio.gather(add_episode_task, update_user_task)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("add_new_memory failed: %s", exc)
            return False
        return True

    async def summarize_conversation(
        self, conversation: Dict[str, Any], history: Tuple[List[str], List[str]]
    ) -> Dict[str, Any]:
        """使用 LLM 将对话总结为面向数据库的洞察。"""
        conv_text = ""
        conv_text += f"User: {conversation.get('question', '')}\n"
        if conversation.get('generated_sql'):
            conv_text += f"SQL: {conversation['generated_sql']}\n"
        if conversation.get('error'):
            conv_text += f"Error: {conversation['error']}\n"
        if conversation.get('answer'):
            conv_text += f"Assistant: {conversation['answer']}\n"
        success_status = conversation.get('success', True)
        conv_text += f"Execution Status: {'Success' if success_status else 'Failed'}\n\n"

        prompt = f"""
                Rewrite the following QueryWeaver-NG question-answer interaction into a
                database-oriented conversational summary for database "{self.graph_id}".

                ### Requirements
                - Always explicitly say: "{self.graph_id} database" (not just "{self.graph_id}").
                - Always include the user id "{self.user_id}" in the summary.
                - Capture the Q&A flow in natural, intuitive language (not just facts).
                - Include the full relevant query results, summarizing key fields if necessary.
                - Keep it concise (2-6 sentences).
                - Emphasize schema, entities, and queries relevant to "{self.graph_id} database".
                - If no relevant database context exists, return an empty string.

                ### Input
                {conv_text}

                ### Output
                A conversational database-oriented summary mentioning both "{self.user_id}" and "{self.graph_id} database".
                """
        try:
            from api.agents.utils import run_completion
            content = await run_completion(
                [{"role": "user", "content": prompt}], temperature=0.1
            )
            return {"database_summary": content.strip()}
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("summarize_conversation failed: %s", exc)
            return {"database_summary": ""}

    async def update_user_information(
        self, conversation: Dict[str, Any], history: Tuple[List[str], List[str]]
    ) -> bool:
        """更新用户 Entity 摘要（参数化，不使用字符串插值）。"""
        if not self.memory_enabled:
            return False
        driver = self.graphiti_client.driver
        try:
            result = await driver.execute_query(
                "MATCH (u:Entity {name: $user_id, group_id: $group_id}) "
                "RETURN u.summary AS summary",
                user_id=self.user_id,
                group_id=self.memory_group_id,
            )
            records = result[0] if isinstance(result, tuple) else result
            summary = records[0].get("summary", "") if records else ""

            conv_text = f"User: {conversation.get('question', '')}\n"
            if conversation.get('generated_sql'):
                conv_text += f"SQL: {conversation['generated_sql']}\n"
            if conversation.get('error'):
                conv_text += f"Error: {conversation['error']}\n"
            if conversation.get('answer'):
                conv_text += f"Assistant: {conversation['answer']}\n"

            prompt = f"""
                You are updating the personal memory of user.
                ### Inputs
                1. Existing user summary (overall + personal info):
                {summary}

                2. Latest Q&A conversational memory:
                {conv_text}

                ### Task
                - Produce a new user summary of his overall preferences and personal information.
                - Preserve existing personal information and preferences.
                - Integrate any new insights.
                - Write in factual third-person style.
                ### Output
                An updated user summary.
                """
            from api.agents.utils import run_completion
            content = await run_completion(
                [{"role": "user", "content": prompt}], temperature=0.1
            )
            await driver.execute_query(
                "MATCH (u:Entity {name: $user_id, group_id: $group_id}) "
                "SET u.summary = $summary",
                user_id=self.user_id,
                group_id=self.memory_group_id,
                summary=content.strip(),
            )
            return True
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("update_user_information failed: %s", exc)
            return False

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------

    async def retrieve_similar_queries(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """从 Chroma 检索过往相似查询（见 docs/07-memory-system.md）。"""
        if not self.memory_enabled:
            return []
        try:
            embedding = await asyncio.to_thread(Config.EMBEDDING_MODEL.embed, query)
            res = await self.stores.chroma.query(
                Config.CHROMA_QUERY_MEMORIES_COLLECTION,
                query_embeddings=[embedding[0]],
                n_results=limit,
                where=query_memory_filter(self.user_id, self.graph_id),
            )
            docs = res.get("documents", [[]])[0]
            metas = res.get("metadatas", [[]])[0]
            out = []
            for doc, meta in zip(docs, metas):
                if not meta:
                    continue
                out.append({
                    "user_query": doc,
                    "sql_query": meta.get("sql_query", ""),
                    "success": meta.get("success", False),
                    "error": meta.get("error", ""),
                })
            return out
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("retrieve_similar_queries failed: %s", exc)
            return []

    async def search_user_summary(self, limit: int = 5) -> str:
        """返回用户画像摘要字符串。"""
        if not self.memory_enabled:
            return ""
        try:
            driver = self.graphiti_client.driver
            result = await driver.execute_query(
                "MATCH (e:Entity {name: $name, group_id: $group_id}) "
                "RETURN e.summary AS summary",
                name=self.user_id,
                group_id=self.memory_group_id,
            )
            records = result[0] if isinstance(result, tuple) else result
            if records:
                return records[0].get("summary", "")
            return ""
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("search_user_summary failed: %s", exc)
            return ""

    async def search_database_facts(self, query: str, limit: int = 5, episode_limit: int = 3) -> str:
        """通过 Graphiti（Neo4j 后端）检索数据库专属事实。"""
        if not self.memory_enabled:
            return ""
        try:
            driver = self.graphiti_client.driver
            result = await driver.execute_query(
                "MATCH (e:Entity {name: $name, group_id: $group_id}) "
                "RETURN e.uuid AS uuid",
                name=f"Database {self.graph_id}",
                group_id=self.memory_group_id,
            )
            records = result[0] if isinstance(result, tuple) else result
            if not records:
                return ""
            center_node_uuid = records[0].get("uuid", "")

            search_kwargs = {
                "query": query,
                "center_node_uuid": center_node_uuid,
                "num_results": limit,
            }
            if _accepts_parameter(self.graphiti_client.search, "group_ids"):
                search_kwargs["group_ids"] = [self.memory_group_id]
            reranked = await self.graphiti_client.search(**search_kwargs)
            facts = []
            for res in reranked:
                if res.source_node_uuid != center_node_uuid and res.target_node_uuid != center_node_uuid:
                    continue
                facts.append(res.fact)
            return "Previous sessions:\n\nFacts:\n" + "\n".join(facts) if facts else ""
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("search_database_facts failed: %s", exc)
            return ""

    async def search_memories(self, query: str, user_limit: int = 5, database_limit: int = 10) -> str:
        """构建组合的内存上下文字符串（见 docs/07-memory-system.md）。"""
        if not self.memory_enabled:
            return ""
        try:
            user_summary_task = self.search_user_summary(limit=user_limit)
            database_facts_task = self.search_database_facts(query=query, limit=database_limit)
            queries_task = self.retrieve_similar_queries(query=query, limit=5)

            user_summary, database_facts, similar_queries = await asyncio.gather(
                user_summary_task, database_facts_task, queries_task, return_exceptions=True
            )
            if isinstance(user_summary, Exception):
                user_summary = ""
            if isinstance(database_facts, Exception):
                database_facts = ""
            if isinstance(similar_queries, Exception):
                similar_queries = []

            memory_context = ""
            if user_summary:
                memory_context += f"(Personal preferences and information):\n{user_summary}\n\n"
            if database_facts:
                memory_context += (
                    f"{self.graph_id} INTERACTION HISTORY (Previous queries and learnings "
                    f"about this database):\n{database_facts}\n\n"
                )

            if similar_queries:
                memory_context += "SIMILAR QUERIES HISTORY:\n"
                successful = [q for q in similar_queries if q.get('success', False)]
                failed = [q for q in similar_queries if not q.get('success', False)]
                if successful:
                    memory_context += "\nSUCCESSFUL QUERIES (Learn from these patterns):\n"
                    for i, q in enumerate(successful, 1):
                        memory_context += f"{i}. Query: \"{q.get('user_query', '')}\"\n"
                        memory_context += f"   Successful SQL: {q.get('sql_query', '')}\n\n"
                if failed:
                    memory_context += "FAILED QUERIES (Avoid these patterns):\n"
                    for i, q in enumerate(failed, 1):
                        memory_context += f"{i}. Query: \"{q.get('user_query', '')}\"\n"
                        memory_context += f"   Failed SQL: {q.get('sql_query', '')}\n"
                        if q.get('error'):
                            memory_context += f"   Error: {q.get('error')}\n"
                        memory_context += "   AVOID this approach.\n\n"
                memory_context += "\n"

            return memory_context
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("search_memories failed: %s", exc)
            return ""

    # ------------------------------------------------------------------
    # 清理（由带记忆的查询完成后触发；不使用 Redis EXPIRE）
    # ------------------------------------------------------------------

    async def clean_memory(self, size: int = 10000) -> int:
        """仅在此用户/数据库的内存作用域内移除旧记录。"""
        if not self.memory_enabled:
            return 0
        deleted = 0
        try:
            where = query_memory_filter(self.user_id, self.graph_id)
            records = await self.stores.chroma.get(
                Config.CHROMA_QUERY_MEMORIES_COLLECTION,
                where=where,
                include=["metadatas"],
            )
            ids = records.get("ids", []) or []
            metadatas = records.get("metadatas", []) or []
            rows = sorted(
                zip(ids, metadatas),
                key=lambda item: int((item[1] or {}).get("timestamp", 0)),
                reverse=True,
            )
            delete_ids = {doc_id for doc_id, _meta in rows[max(0, int(size)):]}
            if Config.MEMORY_TTL_SECONDS is not None:
                cutoff = int(time.time()) - Config.MEMORY_TTL_SECONDS
                delete_ids.update(
                    doc_id for doc_id, meta in rows
                    if int((meta or {}).get("timestamp", 0)) < cutoff
                )
            await self.stores.chroma.delete_ids(
                Config.CHROMA_QUERY_MEMORIES_COLLECTION, sorted(delete_ids)
            )
            deleted += len(delete_ids)

            driver = self.graphiti_client.driver
            result = await driver.execute_query(
                """
                MATCH (n {group_id: $group_id})
                WHERE NOT (n:Entity AND n.name IN $pinned_names)
                WITH n ORDER BY coalesce(n.created_at, n.timestamp, 0) DESC
                SKIP $keep
                DETACH DELETE n
                RETURN count(n) AS deleted_count
                """,
                group_id=self.memory_group_id,
                pinned_names=[self.user_id, f"Database {self.graph_id}"],
                keep=int(size),
            )
            graph_records = result[0] if isinstance(result, tuple) else result
            if graph_records:
                deleted += int(graph_records[0].get("deleted_count", 0))
            return deleted
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("clean_memory failed: %s", exc)
            return deleted


# ---------------------------------------------------------------------------
# Graphiti 客户端构建（统一 OpenAI-compatible 协议 —— S1）
# ---------------------------------------------------------------------------

class OpenAICompatibleGraphitiEmbedder(EmbedderClient):
    """把项目统一 EmbeddingsModel 适配为 Graphiti 异步接口。"""

    def __init__(self, model):
        self.model = model

    async def create(self, input_data) -> list[float]:
        vectors = await asyncio.to_thread(self.model.embed, input_data)
        if not vectors:
            raise ValueError("Embedding endpoint returned no vectors")
        return vectors[0]

    async def create_batch(self, input_data_list: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.model.embed, input_data_list)


class ReciprocalRankReranker(CrossEncoderClient):
    """无外部模型依赖的稳定重排器；保持输入顺序并赋予倒数排名分数。"""

    async def rank(
        self, query: str, passages: list[str]
    ) -> list[tuple[str, float]]:
        del query
        return [
            (passage, 1.0 / (index + 1))
            for index, passage in enumerate(passages)
        ]


def create_graphiti_client(neo4j_driver: Neo4jDriver) -> Optional[Graphiti]:
    """使用两个兼容端点构造 Graphiti，不推断其实际供应商。"""
    if not Config.LLM_API_KEY or not Config.EMBEDDING_API_KEY:
        log.warning(
            "Memory requires configured LLM_API_KEY and embedding credentials; "
            "memory will be disabled."
        )
        return None

    llm_config = LLMConfig(
        api_key=Config.LLM_API_KEY,
        base_url=Config.LLM_BASE_URL,
        model=Config.LLM_MODEL,
        small_model=os.environ.get("LLM_SMALL_MODEL") or Config.LLM_MODEL,
        temperature=0,
    )
    return Graphiti(
        graph_driver=neo4j_driver,
        llm_client=OpenAIGenericClient(
            config=llm_config,
            structured_output_mode=Config.LLM_STRUCTURED_OUTPUT_MODE,
        ),
        embedder=OpenAICompatibleGraphitiEmbedder(Config.EMBEDDING_MODEL),
        cross_encoder=ReciprocalRankReranker(),
    )
