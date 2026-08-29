"""混合检索层：``find()`` 编排向量召回（Chroma）+
图扩展（Neo4j）+ 应用层合并/预算（budget）。

两条路径（docs/04-retrieval-layer.md）：
- 路径 A（LLM 改写）：自然语言查询 → LLM 生成表/列描述
  → 三阶段检索（原有功能）。
- 路径 B（重新规划）：AnalysisAgent 直接提供描述 → 跳过
  LLM → 三阶段检索（动态重新规划循环）。

``db`` 参数是 :class:`~api.storage.Stores` 句柄（Neo4j + Chroma）。
"""

import asyncio
import json
import logging
import re
from itertools import combinations
from typing import Any, List, Optional

from pydantic import BaseModel

from api.config import Config
from api.core.db_resolver import resolve_stores
from api.agents.utils import run_completion

log = logging.getLogger(__name__)


class TableDescription(BaseModel):
    """表描述"""
    name: str
    description: str


class ColumnDescription(BaseModel):
    """列描述"""
    name: str
    description: str


class Descriptions(BaseModel):
    """表列表"""
    tables_descriptions: list[TableDescription]
    columns_descriptions: list[ColumnDescription]


# ---------------------------------------------------------------------------
# 基于 Neo4j 的 schema 图读取器
# ---------------------------------------------------------------------------

async def get_db_description(graph_id: str, db=None) -> tuple[str, str]:
    """返回 Database 节点的 ``(description, url)``。"""
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        "MATCH (d:Database {graph_id: $graph_id}) "
        "RETURN d.description AS description, d.url AS url",
        graph_id=graph_id,
    )
    if not records:
        return ("No description available for this database.",
                "No URL available for this database.")
    return (
        records[0].get("description", "No description available for this database."),
        records[0].get("url", "No URL available for this database."),
    )


async def get_user_rules(graph_id: str, db=None) -> str:
    """返回图的自定义 SQL 规则（未设置时返回空字符串）。"""
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        "MATCH (d:Database {graph_id: $graph_id}) RETURN d.user_rules AS user_rules",
        graph_id=graph_id,
    )
    if not records or not records[0].get("user_rules"):
        return ""
    return records[0]["user_rules"]


async def set_user_rules(graph_id: str, user_rules: str, db=None) -> None:
    """设置图的自定义 SQL 规则。"""
    stores = resolve_stores(db)
    await stores.neo4j.run(
        "MERGE (d:Database {graph_id: $graph_id}) SET d.user_rules = $user_rules",
        graph_id=graph_id,
        user_rules=user_rules,
    )


# ---------------------------------------------------------------------------
# find() — 三阶段检索
# ---------------------------------------------------------------------------

async def _llm_describe(
    queries_history: List[str], db_description: Optional[str]
) -> tuple[List[str], List[str]]:
    """路径 A：将自然语言查询改写为表/列描述。"""
    user_query = queries_history[-1]
    previous_queries = queries_history[:-1]

    content = await run_completion(
        [
            {
                "role": "system",
                "content": Config.FIND_SYSTEM_PROMPT.format(db_description=db_description),
            },
            {
                "role": "user",
                "content": json.dumps({
                    "previous_user_queries": previous_queries,
                    "user_query": user_query,
                }),
            },
        ],
        response_format=Descriptions,
        temperature=0,
    )
    json_data = json.loads(content)
    descriptions = Descriptions(**json_data)
    table_descs = [d.description for d in descriptions.tables_descriptions]
    column_descs = [d.description for d in descriptions.columns_descriptions]
    return table_descs, column_descs


async def _vector_recall(
    stores,
    graph_id: str,
    table_descs: List[str],
    column_descs: List[str],
    top_k: int,
) -> List[str]:
    """阶段 ①：对描述进行 embedding 并从 Chroma 召回匹配的表。

    返回命中表名的有序列表（先返回表，再返回命中列所属的父表），已去重。
    """
    all_descs = table_descs + column_descs
    if not all_descs:
        return []

    try:
        embeddings = await asyncio.to_thread(Config.EMBEDDING_MODEL.embed, all_descs)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning(
            "Embedding failed during vector recall (%s); returning empty",
            type(exc).__name__,
        )
        return []

    table_embs = embeddings[:len(table_descs)]
    column_embs = embeddings[len(table_descs):]

    hit_names: List[str] = []

    if table_embs:
        try:
            res = await stores.chroma.query(
                Config.CHROMA_TABLES_COLLECTION,
                query_embeddings=table_embs,
                n_results=top_k,
                where={"graph_id": graph_id},
            )
            for meta_batch in res.get("metadatas", []):
                for meta in meta_batch or []:
                    if meta and meta.get("name") and meta["name"] not in hit_names:
                        hit_names.append(meta["name"])
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Chroma table recall failed (%s); degrading", type(exc).__name__)

    if column_embs:
        try:
            res = await stores.chroma.query(
                Config.CHROMA_COLUMNS_COLLECTION,
                query_embeddings=column_embs,
                n_results=top_k,
                where={"graph_id": graph_id},
            )
            for meta_batch in res.get("metadatas", []):
                for meta in meta_batch or []:
                    if meta and meta.get("table_name") and meta["table_name"] not in hit_names:
                        hit_names.append(meta["table_name"])
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Chroma column recall failed (%s); degrading", type(exc).__name__)

    return hit_names


async def _fetch_table_details(stores, graph_id: str, names: List[str]) -> List[list]:
    """阶段 ②a：为给定名称获取完整的表详情（列）。"""
    if not names:
        return []
    records = await stores.neo4j.run(
        """
        MATCH (t:Table {graph_id: $graph_id})
        WHERE t.name IN $names
        OPTIONAL MATCH (c:Column {graph_id: $graph_id})-[:BELONGS_TO]->(t)
        RETURN t.name AS name, t.description AS description,
               t.foreign_keys AS foreign_keys,
               collect({
                   columnName: c.name,
                   description: c.description,
                   dataType: c.type,
                   keyType: c.key_type,
                   nullable: c.nullable
               }) AS columns
        ORDER BY t.name
        """,
        graph_id=graph_id,
        names=names,
    )
    rows_by_name = {}
    for r in records:
        columns = [
            c for c in (r["columns"] or [])
            if isinstance(c, dict) and c.get("columnName")
        ]
        rows_by_name[r["name"]] = [
            r["name"], r["description"], r["foreign_keys"], columns,
        ]
    # Neo4j's ORDER BY is useful for deterministic records, but relevance is
    # encoded by ``names``.  Restore that order before applying any budget.
    return [rows_by_name[name] for name in names if name in rows_by_name]


async def _fetch_complete_schema_for_small_database(
    stores, graph_id: str, max_tables: int,
) -> List[list]:
    """Return the complete schema only when the graph is demonstrably small."""

    records = await stores.neo4j.run(
        "MATCH (t:Table {graph_id: $graph_id}) "
        "RETURN t.name AS name ORDER BY t.name LIMIT $limit",
        graph_id=graph_id,
        limit=max_tables + 1,
    )
    names = [record.get("name") for record in records if record.get("name")]
    if not names or len(names) > max_tables:
        return []
    return await _fetch_table_details(stores, graph_id, names)


async def _fetch_sphere(stores, graph_id: str, names: List[str]) -> List[str]:
    """阶段 ②b：给定表的一跳外键邻居表。"""
    if not names:
        return []
    try:
        records = await stores.neo4j.run(
            """
            MATCH (n:Table {graph_id: $graph_id})
            WHERE n.name IN $names
            MATCH (n)-[:BELONGS_TO]-(:Column)-[:REFERENCES]-(:Column)-[:BELONGS_TO]-(m:Table {graph_id: $graph_id})
            WHERE m.name <> n.name
            RETURN DISTINCT m.name AS name
            """,
            graph_id=graph_id,
            names=names,
        )
        return [r["name"] for r in records]
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Sphere expansion failed (%s); returning empty", type(exc).__name__)
        return []


async def _fetch_connecting(stores, graph_id: str, names: List[str]) -> List[str]:
    """阶段 ②c：命中表两两之间最短路径上的表。"""
    pairs = [list(pair) for pair in combinations(names, 2)]
    if not pairs:
        return []
    try:
        records = await stores.neo4j.run(
            """
            UNWIND $pairs AS pair
            MATCH (a:Table {graph_id: $graph_id, name: pair[0]})
            MATCH (b:Table {graph_id: $graph_id, name: pair[1]})
            MATCH p = allShortestPaths((a)-[*..6]-(b))
            UNWIND nodes(p) AS n
            WITH DISTINCT n
            WHERE 'Table' IN labels(n)
               OR ('Column' IN labels(n) AND n.key_type = 'PRIMARY KEY')
            WITH n,
                 'Table' IN labels(n) AS is_table,
                 ('Column' IN labels(n) AND n.key_type = 'PRIMARY KEY') AS is_pri_column
            OPTIONAL MATCH (n)-[:BELONGS_TO]->(parent:Table {graph_id: $graph_id})
            WHERE is_pri_column
            WITH CASE
                   WHEN is_table THEN n.name
                   WHEN is_pri_column THEN parent.name
                   ELSE null
                 END AS table_name
            WHERE table_name IS NOT NULL
            RETURN DISTINCT table_name AS name
            """,
            graph_id=graph_id,
            pairs=pairs,
        )
        return [r["name"] for r in records]
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Connecting-table search failed (%s); returning empty", type(exc).__name__)
        return []


async def find(  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
    graph_id: str,
    queries_history: List[str],
    db_description: str = None,
    db=None,
    descriptions: Optional[dict] = None,
    top_k: int = None,
    existing_tables: Optional[List[list]] = None,
    include_neighbor: bool = False,
    return_evidence: bool = False,
) -> Any:
    """查找与查询相关的表/列（见 docs/04-retrieval-layer.md）。

    Args:
        graph_id: 命名空间化的图标识符。
        queries_history: 先前的查询；最后一个为当前查询。
        db_description: 可选的数据库描述。
        db: 可选的 ``Stores`` 句柄；为 None 时使用服务端单例。
        descriptions: 路径 B 的描述 ``{"tables": [...], "columns": [...]}``；
            提供时完全跳过 LLM 改写步骤。
        top_k: 每条描述的 Chroma 召回数量（默认 ``VECTOR_TOP_K``）。

    Returns:
        ``[name, description, "Foreign keys: "+json, [column dict]]`` 的列表。
    """
    if Config.SCHEMA_RETRIEVAL_V2_ENABLED:
        # Local import avoids making the compatibility facade part of the
        # retrieval package's dependency graph.
        from api.retrieval.service import retrieve_schema_v2  # pylint: disable=import-outside-toplevel

        raw_question = str(queries_history[-1]).strip() if queries_history else None
        if descriptions is not None:
            table_descs = descriptions.get("tables", []) or []
            column_descs = descriptions.get("columns", []) or []
            replan = True
        else:
            try:
                table_descs, column_descs = await _llm_describe(
                    queries_history, db_description,
                )
            except Exception as exc:  # pylint: disable=broad-exception-caught
                log.warning(
                    "LLM description rewrite failed (%s); using raw-query recall",
                    type(exc).__name__,
                )
                table_descs, column_descs = [], []
            replan = False
        result = await retrieve_schema_v2(
            graph_id,
            list(table_descs),
            list(column_descs),
            db=db,
            existing_tables=existing_tables,
            replan=replan,
            include_neighbor=include_neighbor,
            raw_query=None if replan else raw_question,
            candidate_k=top_k,
        )
        # The compatibility facade historically returned a bounded complete
        # schema for small databases when vector recall (including the raw
        # question route) produced no rows.  Preserve that safe degradation
        # for list callers during the V2 rollout; evidence callers keep the
        # typed empty result so the pipeline can apply its own fallback stage.
        if not return_evidence and not result.tables:
            return await _fetch_complete_schema_for_small_database(
                resolve_stores(db),
                graph_id,
                Config.FULL_SCHEMA_FALLBACK_MAX_TABLES,
            )
        return result if return_evidence else result.tables

    top_k = top_k or Config.VECTOR_TOP_K
    stores = resolve_stores(db)

    if descriptions is not None:
        table_descs = descriptions.get("tables", []) or []
        column_descs = descriptions.get("columns", []) or []
    else:
        try:
            table_descs, column_descs = await _llm_describe(
                queries_history, db_description
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning(
                "LLM description rewrite failed (%s); using raw-query recall",
                type(exc).__name__,
            )
            table_descs, column_descs = [], []

    # 阶段 ①：向量召回（Chroma，不涉及 LLM）
    hit_names = await _vector_recall(
        stores, graph_id, table_descs, column_descs, top_k,
    )
    if not hit_names:
        # Rewrite output can be empty or fail to match the index.  The raw
        # current question is an independent embedding signal and must be
        # tried before declaring retrieval failure.
        raw_question = str(queries_history[-1]).strip() if queries_history else ""
        hit_names = await _vector_recall(
            stores,
            graph_id,
            [raw_question] if raw_question else [],
            [],
            top_k,
        )
    if not hit_names:
        # A complete-schema fallback is bounded by database size, not prompt
        # truncation.  Larger databases fail explicitly in the V2 stage.
        return await _fetch_complete_schema_for_small_database(
            stores,
            graph_id,
            Config.FULL_SCHEMA_FALLBACK_MAX_TABLES,
        )

    # 阶段 ②：图扩展（Neo4j）
    sphere_names = await _fetch_sphere(stores, graph_id, hit_names)
    connecting_names = await _fetch_connecting(stores, graph_id, hit_names)

    ordered_names: List[str] = []
    for name in hit_names + connecting_names + sphere_names:
        if name not in ordered_names:
            ordered_names.append(name)

    rows = await _fetch_table_details(stores, graph_id, ordered_names)

    # 阶段 ③：合并 + 归一化（去重并保持顺序）
    return merge_table_results([], rows)


# ---------------------------------------------------------------------------
# 合并、预算与描述归一化辅助函数（见 docs/04、05）。
# ---------------------------------------------------------------------------

def merge_table_results(prev: List[list], new: List[list]) -> List[list]:
    """Merge schema rows while preserving same-table column progress.

    Table names are compared case-insensitively.  A supplementary retrieval
    can therefore add columns to an already-present wide table without
    duplicating that table.  Existing non-empty descriptions/FK metadata and
    first-seen column order are retained; only genuinely new fields are
    appended.  New rows still receive the historical one-time FK prefix.
    """

    def _row_name(row: Any) -> str:
        return str(row[0]).strip() if isinstance(row, (list, tuple)) and row else ""

    def _columns(row: Any) -> list:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            return []
        return [dict(item) if isinstance(item, dict) else item for item in (row[3] or [])]

    def _nonempty(value: Any) -> bool:
        return value not in (None, "", [], ())

    def _has_fk_metadata(value: Any) -> bool:
        if not _nonempty(value):
            return False
        text = str(value).strip()
        return text not in {"[]", "Foreign keys: []", "Foreign keys: null"}

    def _normalize_fk(value: Any) -> str:
        fk = value or "[]"
        if isinstance(fk, str) and fk.startswith("Foreign keys: "):
            return fk
        return "Foreign keys: " + str(fk)

    merged: List[list] = []
    index_by_name: dict[str, int] = {}
    for raw_row in prev:
        name = _row_name(raw_row)
        if not name:
            continue
        key = name.casefold()
        if key in index_by_name:
            # Be defensive with callers that already supplied duplicates.
            continue
        row = list(raw_row)
        while len(row) < 4:
            row.append([] if len(row) == 3 else "")
        row[3] = _columns(raw_row)
        index_by_name[key] = len(merged)
        merged.append(row)

    for raw_row in new:
        name = _row_name(raw_row)
        if not name:
            continue
        key = name.casefold()
        incoming_columns = _columns(raw_row)
        if key not in index_by_name:
            description = raw_row[1] if len(raw_row) > 1 else ""
            fk = _normalize_fk(raw_row[2] if len(raw_row) > 2 else "[]")
            merged.append([name, description, fk, incoming_columns])
            index_by_name[key] = len(merged) - 1
            continue

        target = merged[index_by_name[key]]
        if len(target) < 4:
            target.extend([""] * (4 - len(target)))
        incoming_description = raw_row[1] if len(raw_row) > 1 else ""
        if not _nonempty(target[1]) and _nonempty(incoming_description):
            target[1] = incoming_description
        incoming_fk = raw_row[2] if len(raw_row) > 2 else "[]"
        if not _has_fk_metadata(target[2]) and _has_fk_metadata(incoming_fk):
            target[2] = _normalize_fk(incoming_fk)
        seen_columns = {
            str(column.get("columnName")).casefold()
            for column in target[3]
            if isinstance(column, dict) and column.get("columnName")
        }
        for column in incoming_columns:
            if not isinstance(column, dict) or not column.get("columnName"):
                # Preserve unusual legacy column payloads only when the
                # existing table has no equivalent structured column.
                if column not in target[3]:
                    target[3].append(column)
                continue
            column_key = str(column["columnName"]).casefold()
            if column_key not in seen_columns:
                target[3].append(column)
                seen_columns.add(column_key)

    return merged


def apply_schema_budget(
    tables: List[list],
    mark_new: Optional[list] = None,
    round_no: Optional[int] = None,
    max_tables: Optional[int] = None,
) -> tuple[List[list], bool]:
    """为新发现的表加标注并截断到 ``max_tables``。

    传入顺序已编码了优先级（初始命中在前，后续轮次的追加在后），
    因此截断能保留优先级。返回 ``(tables, truncated)``。
    """
    max_tables = max_tables or Config.MAX_SCHEMA_TABLES
    mark_new = set(mark_new or [])

    annotated: List[list] = []
    for t in tables:
        name = t[0]
        if name in mark_new:
            desc = f"{t[1]} (newly discovered, round {round_no})" if round_no else t[1]
            annotated.append([name, desc, t[2], t[3]])
        else:
            annotated.append(t)

    truncated = len(annotated) > max_tables
    return annotated[:max_tables], truncated


def normalize_descriptions(
    answer: dict,
    used: set,
    max_each: int = 5,
) -> Optional[dict]:
    """从分析结果中提取干净、去重的重新规划描述。

    当两者都为空时返回 ``{"tables": [...], "columns": [...]}`` 或 ``None``
    。``used`` 跨轮次累积，以避免对相同描述重复 embedding。
    """
    def _clean(raw):
        if isinstance(raw, str):
            items = [s.strip() for s in re.split(r"[\n,]", raw) if s.strip()]
        elif isinstance(raw, list):
            items = [str(s).strip() for s in raw if str(s).strip()]
        else:
            items = []
        out, seen = [], set()
        for it in items[:max_each]:
            key = it.lower()
            if key in used or key in seen:
                continue
            seen.add(key)
            used.add(key)
            out.append(it)
        return out

    tables = _clean(answer.get("table_descriptions"))
    columns = _clean(answer.get("column_descriptions"))
    result = {"tables": tables, "columns": columns}
    return result if (tables or columns) else None
