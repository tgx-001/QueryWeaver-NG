"""双存储的写入/同步编排（Neo4j 图形优先 + Chroma 向量）。

这是加载器在从源数据库提取 ``entities`` 和 ``relationships`` 后调用的唯一
入口。契约见 docs/03-schema-extraction.md 和
docs/02-storage-layer.md。
"""
# pylint: disable=duplicate-code

import asyncio
from dataclasses import dataclass, field
import inspect
import json
import logging
from typing import Any, Optional

from api.config import Config

log = logging.getLogger(__name__)

# 列 embedding 按此大小的批次计算（见 docs/03-schema-extraction.md）。
_EMBED_BATCH = 100


def resolve_stores(db: Optional[Any] = None) -> Any:
    """Resolve stores lazily to keep direct storage imports cycle-free."""

    if db is not None:
        return db
    # Importing api.core at module import time loads the loader modules, whose
    # compatibility imports point back to this module.  Delay that path until
    # a caller actually requests the process-wide default stores.
    from api.core.db_resolver import resolve_stores as _resolve_stores  # pylint: disable=import-outside-toplevel
    return _resolve_stores()


@dataclass
class PreparedSchema:  # pylint: disable=too-many-instance-attributes
    """完全准备好的双存储负载，可不经 LLM 调用直接提交。"""

    graph_id: str
    entities: dict
    relationships: dict
    db_name: str
    # The URL is needed only at the storage write boundary.  Never include it
    # in repr/logging or safe public payloads.
    db_url: str = field(repr=False)
    db_description: str
    table_payload: dict
    column_payload: dict

    def to_dict(self) -> dict[str, Any]:
        """Return safe metadata without the connection URL or full payloads."""

        return {
            "graph_id": self.graph_id,
            "db_name": self.db_name,
            "table_count": len(self.entities),
            "column_count": len(self.column_payload.get("ids", [])),
        }


async def _embed(texts: list[str]) -> list[list[float]]:
    """通过配置的 LiteLLM 模型对文本列表进行 embedding（线程池执行）。"""
    def _do() -> list[list[float]]:
        return Config.EMBEDDING_MODEL.embed(texts)
    return await asyncio.to_thread(_do)


def _sample_values_suffix(sample_values: list[str]) -> str:
    """为列描述构建 ``(Sample values: ...)`` 后缀。"""
    if not sample_values:
        return ""
    joined = ", ".join(f"({v})" for v in sample_values)
    return f" (Sample values: {joined})"


async def _build_embeddings(  # pylint: disable=too-many-locals
    graph_id: str,
    entities: dict,
) -> tuple[dict, dict]:
    """计算表和列的 embeddings，返回对齐的 upsert 负载。

    返回 ``(table_payload, column_payload)``，其中每个负载是包含
    ``ids``/``embeddings``/``documents``/``metadatas`` 的字典。embedding
    计算失败的列会被跳过（向量丢失只会降低召回率；图形仍是权威来源）。
    """
    # ---- 表 ----
    table_ids, table_docs, table_metas, table_embs = [], [], [], []
    for table_name, tinfo in entities.items():
        doc = tinfo["description"]
        table_ids.append(f"{graph_id}::{table_name}")
        table_docs.append(doc)
        table_metas.append({"graph_id": graph_id, "name": table_name})
    try:
        table_embs = await _embed(table_docs) if table_docs else []
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Table batch embedding failed (%s); falling back per table", exc)
        table_embs = []
        for doc in table_docs:
            try:
                table_embs.extend(await _embed([doc]))
            except Exception:  # pylint: disable=broad-exception-caught
                table_embs.append(None)  # 占位符，稍后过滤

    table_payload = _aligned_payload(table_ids, table_embs, table_docs, table_metas)

    # ---- 列（纯描述，不含示例值）----
    col_ids, col_docs, col_metas, col_embs = [], [], [], []
    for table_name, tinfo in entities.items():
        for col_name, cinfo in tinfo["columns"].items():
            col_ids.append(f"{graph_id}::{table_name}::{col_name}")
            col_docs.append(cinfo["description"])
            col_metas.append(
                {"graph_id": graph_id, "table_name": table_name, "name": col_name}
            )

    for start in range(0, len(col_docs), _EMBED_BATCH):
        batch = col_docs[start:start + _EMBED_BATCH]
        try:
            col_embs.extend(await _embed(batch))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Column batch embedding failed (%s); falling back per column", exc)
            for doc in batch:
                try:
                    col_embs.extend(await _embed([doc]))
                except Exception:  # pylint: disable=broad-exception-caught
                    col_embs.append(None)

    column_payload = _aligned_payload(col_ids, col_embs, col_docs, col_metas)
    return table_payload, column_payload


def _aligned_payload(ids, embeddings, documents, metadatas) -> dict:
    """丢弃 embedding 为 None 的条目（保持 ids/embs/docs/meta 对齐）。"""
    out_ids, out_embs, out_docs, out_metas = [], [], [], []
    for i, emb, doc, meta in zip(ids, embeddings, documents, metadatas):
        if emb is None:
            continue
        out_ids.append(i)
        out_embs.append(emb)
        out_docs.append(doc)
        out_metas.append(meta)
    return {
        "ids": out_ids,
        "embeddings": out_embs,
        "documents": out_docs,
        "metadatas": out_metas,
    }


async def _write_neo4j(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    stores,
    graph_id: str,
    entities: dict,
    relationships: dict,
    db_name: str,
    db_url: str,
    db_description: str,
) -> None:
    """将 Database/Table/Column 节点及边写入 Neo4j（图形优先）。"""
    neo4j = stores.neo4j

    await neo4j.run(
        """
        MERGE (d:Database {graph_id: $graph_id})
        SET d.name = $db_name, d.description = $description, d.url = $url
        """,
        graph_id=graph_id,
        db_name=db_name,
        description=db_description,
        url=db_url,
    )

    for table_name, tinfo in entities.items():
        fk_json = json.dumps(tinfo.get("foreign_keys", []))
        await neo4j.run(
            """
            MERGE (t:Table {graph_id: $graph_id, name: $table_name})
            SET t.description = $description, t.foreign_keys = $foreign_keys
            """,
            graph_id=graph_id,
            table_name=table_name,
            description=tinfo["description"],
            foreign_keys=fk_json,
        )

        for col_name, cinfo in tinfo["columns"].items():
            final_desc = cinfo["description"] + _sample_values_suffix(
                cinfo.get("sample_values", [])
            )
            await neo4j.run(
                """
                MERGE (c:Column {graph_id: $graph_id, table_name: $table_name, name: $col_name})
                SET c.type = $type, c.nullable = $nullable, c.key_type = $key_type,
                    c.description = $description
                WITH c
                MATCH (t:Table {graph_id: $graph_id, name: $table_name})
                MERGE (c)-[:BELONGS_TO]->(t)
                """,
                graph_id=graph_id,
                table_name=table_name,
                col_name=col_name,
                type=cinfo.get("type", "unknown"),
                nullable=cinfo.get("null", "unknown"),
                key_type=cinfo.get("key", "NONE"),
                description=final_desc,
            )

    # REFERENCES 边（在约束组内按 rel_name 去重）
    for rel_name, rel_group in relationships.items():
        for rel in rel_group:
            await neo4j.run(
                """
                MATCH (s:Column {graph_id: $graph_id, table_name: $st, name: $sc})
                MATCH (t:Column {graph_id: $graph_id, table_name: $tt, name: $tc})
                MERGE (s)-[:REFERENCES {rel_name: $rel_name, note: $note}]->(t)
                """,
                graph_id=graph_id,
                st=rel["from"],
                sc=rel["source_column"],
                tt=rel["to"],
                tc=rel["target_column"],
                rel_name=rel_name,
                note=rel.get("note", ""),
            )


async def prepare_schema(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    graph_id: str,
    entities: dict,
    relationships: dict,
    db_name: str,
    db_url: str,
    db=None,  # pylint: disable=unused-argument
) -> PreparedSchema:
    """在替换已存储数据之前，先完成所有可能失败的 LLM/embedding 工作。"""
    from api.utils import create_combined_description, generate_db_description  # pylint: disable=import-outside-toplevel

    # 1. LLM 表描述增强（就地修改 entities）
    try:
        await create_combined_description(entities)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("create_combined_description failed (%s); using raw table names", exc)

    # 2. LLM 数据库描述
    try:
        db_description = await generate_db_description(db_name, list(entities.keys()))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("generate_db_description failed (%s)", exc)
        db_description = f"{db_name} database."

    # 3. Embeddings（表 + 列）
    table_payload, column_payload = await _build_embeddings(graph_id, entities)

    return PreparedSchema(
        graph_id=graph_id,
        entities=entities,
        relationships=relationships,
        db_name=db_name,
        db_url=db_url,
        db_description=db_description,
        table_payload=table_payload,
        column_payload=column_payload,
    )


async def _phase(phase_callback, phase: str) -> None:
    """Notify an optional phase observer without imposing an async API."""

    if phase_callback is None:
        return
    result = phase_callback(phase)
    if inspect.isawaitable(result):
        await result


async def commit_prepared_schema(
    stores,
    prepared: PreparedSchema,
    *,
    phase_callback=None,
) -> None:
    """Commit a prepared schema using explicit, observable write phases.

    Preparation is deliberately separate from this function.  Callers can
    therefore finish LLM/embedding work before any existing snapshot is
    touched.  This is the public equivalent of the historical
    ``_commit_prepared`` helper.
    """

    await _phase(phase_callback, "write_neo4j")
    await _write_neo4j(
        stores,
        prepared.graph_id,
        prepared.entities,
        prepared.relationships,
        prepared.db_name,
        prepared.db_url,
        prepared.db_description,
    )

    await _phase(phase_callback, "write_chroma_tables")
    if prepared.table_payload["ids"]:
        await stores.chroma.upsert(
            Config.CHROMA_TABLES_COLLECTION,
            ids=prepared.table_payload["ids"],
            embeddings=prepared.table_payload["embeddings"],
            documents=prepared.table_payload["documents"],
            metadatas=prepared.table_payload["metadatas"],
        )

    await _phase(phase_callback, "write_chroma_columns")
    if prepared.column_payload["ids"]:
        await stores.chroma.upsert(
            Config.CHROMA_COLUMNS_COLLECTION,
            ids=prepared.column_payload["ids"],
            embeddings=prepared.column_payload["embeddings"],
            documents=prepared.column_payload["documents"],
            metadatas=prepared.column_payload["metadatas"],
        )

    log.info(
        "write_schema done for %s: %d tables, %d columns",
        prepared.graph_id,
        len(prepared.entities),
        len(prepared.column_payload["ids"]),
    )


async def replace_prepared_schema(
    stores,
    prepared: PreparedSchema,
    *,
    phase_callback=None,
) -> None:
    """Delete one graph's old snapshot, then commit a prepared replacement.

    The caller must invoke :func:`prepare_schema` first.  Deletion therefore
    cannot happen merely because preparation or embedding failed, although a
    failure during this delete+write sequence can still leave a partial state.
    """

    delete_neo4j = getattr(stores.neo4j, "delete_schema", stores.neo4j.delete_graph)
    await _phase(phase_callback, "delete_neo4j")
    await delete_neo4j(prepared.graph_id)
    await _phase(phase_callback, "delete_chroma_tables")
    await stores.chroma.delete(Config.CHROMA_TABLES_COLLECTION, {"graph_id": prepared.graph_id})
    await _phase(phase_callback, "delete_chroma_columns")
    await stores.chroma.delete(Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": prepared.graph_id})
    await commit_prepared_schema(stores, prepared, phase_callback=phase_callback)


async def _commit_prepared(stores, prepared: PreparedSchema) -> None:
    """Backward-compatible private alias for :func:`commit_prepared_schema`."""

    await commit_prepared_schema(stores, prepared)


async def write_schema(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    graph_id: str,
    entities: dict,
    relationships: dict,
    db_name: str,
    db_url: str,
    db=None,
) -> None:
    """先准备，再提交一个新的/合并的 schema 负载。"""
    stores = resolve_stores(db)
    prepared = await prepare_schema(
        graph_id, entities, relationships, db_name, db_url, db=stores
    )
    await commit_prepared_schema(stores, prepared)


async def refresh_schema(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    graph_id: str,
    entities: dict,
    relationships: dict,
    db_name: str,
    db_url: str,
    db=None,
) -> None:
    """准备完整的负载，然后替换已存储的 schema 快照。"""
    stores = resolve_stores(db)
    prepared = await prepare_schema(
        graph_id, entities, relationships, db_name, db_url, db=stores
    )
    await replace_prepared_schema(stores, prepared)


async def delete_schema(graph_id: str, db=None) -> None:
    """从两个存储中移除某个图的 schema（见 docs/02-storage-layer.md）。"""
    stores = resolve_stores(db)
    delete_neo4j = getattr(stores.neo4j, "delete_schema", stores.neo4j.delete_graph)
    await delete_neo4j(graph_id)
    await stores.chroma.delete(Config.CHROMA_TABLES_COLLECTION, {"graph_id": graph_id})
    await stores.chroma.delete(Config.CHROMA_COLUMNS_COLLECTION, {"graph_id": graph_id})
