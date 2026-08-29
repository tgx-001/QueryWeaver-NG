"""指标的双存储写入（见 docs/11-metrics-layer.md）。

Neo4j（图形优先）存储 Metric/MetricCaliber 节点及 HAS_CALIBER 边，并在被引用的
``table.column`` 能在 schema 图中解析到时物化 ``USES`` 边。Chroma（向量）在
``qw_metrics`` 中存储用于召回的文档。
"""

import asyncio
import hashlib
import logging
from typing import List

from api.config import Config
from api.core.db_resolver import resolve_stores
from api.metrics.models import Metric

log = logging.getLogger(__name__)


def _metric_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def _document(metric: Metric) -> str:
    parts = [metric.name, " ".join(metric.synonyms), metric.description]
    for cal in metric.calibers:
        parts.append(cal.name)
        parts.append(cal.definition)
        parts.append(cal.formula)
    return " ".join(p for p in parts if p)


async def _embed(text: str) -> list[float]:
    def _do() -> list:
        return Config.EMBEDDING_MODEL.embed(text)
    result = await asyncio.to_thread(_do)
    return result[0]


async def _resolve_uses(stores, graph_id: str, metric_name: str, cal_name: str,
                        referenced_columns: List[str]) -> None:
    """对于能在 schema 图中解析的引用，物化 ``USES`` 边。"""
    for ref in referenced_columns:
        if "." not in ref:
            continue
        table, column = ref.split(".", 1)
        # 先解析到 Column；不带列名的裸表引用（无列）会被跳过。
        resolved = await stores.neo4j.run(
            """
            MATCH (c:MetricCaliber {graph_id: $graph_id, metric_name: $metric_name, name: $cal_name})
            MATCH (col:Column {graph_id: $graph_id, table_name: $table, name: $column})
            MERGE (c)-[:USES]->(col)
            """,
            graph_id=graph_id, metric_name=metric_name, cal_name=cal_name,
            table=table, column=column,
        )
        # 若找不到匹配的 Column，则尝试直接关联父 Table。
        if not resolved:
            await stores.neo4j.run(
                """
                MATCH (c:MetricCaliber {graph_id: $graph_id, metric_name: $metric_name, name: $cal_name})
                MATCH (t:Table {graph_id: $graph_id, name: $table})
                MERGE (c)-[:USES]->(t)
                """,
                graph_id=graph_id, metric_name=metric_name, cal_name=cal_name,
                table=table,
            )


async def write_metrics(
    graph_id: str,
    metrics: List[Metric],
    db=None,
    *,
    source_import_id: str = "",
) -> None:
    """将指标实体写入 Neo4j 和 Chroma（幂等）。"""
    if not metrics:
        return

    stores = resolve_stores(db)
    table_payloads = {"ids": [], "embeddings": [], "documents": [], "metadatas": []}

    for metric in metrics:
        default_caliber = metric.default_caliber or ""
        await stores.neo4j.run(
            """
            MERGE (m:Metric {graph_id: $graph_id, name: $name})
            SET m.description = $description,
                m.synonyms = $synonyms,
                m.default_caliber = $default_caliber,
                m.source_import_id = $source_import_id
            """,
            graph_id=graph_id,
            name=metric.name,
            description=metric.description,
            synonyms=metric.synonyms,
            default_caliber=default_caliber,
            source_import_id=source_import_id,
        )

        for cal in metric.calibers:
            await stores.neo4j.run(
                """
                MERGE (c:MetricCaliber {graph_id: $graph_id, metric_name: $metric_name, name: $name})
                SET c.definition = $definition,
                    c.formula = $formula,
                    c.sql_template = $sql_template,
                    c.referenced_columns = $referenced_columns,
                    c.is_default = $is_default
                WITH c
                MATCH (m:Metric {graph_id: $graph_id, name: $metric_name})
                MERGE (m)-[:HAS_CALIBER]->(c)
                """,
                graph_id=graph_id,
                metric_name=metric.name,
                name=cal.name,
                definition=cal.definition,
                formula=cal.formula,
                sql_template=cal.sql_template,
                referenced_columns=cal.referenced_columns,
                is_default=cal.is_default,
            )
            await _resolve_uses(stores, graph_id, metric.name, cal.name, cal.referenced_columns)

        doc = _document(metric)
        try:
            embedding = await _embed(doc)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Metric embedding failed for %s (%s); skipping vector", metric.name, exc)
            continue

        table_payloads["ids"].append(f"{graph_id}::{_metric_id(metric.name)}")
        table_payloads["embeddings"].append(embedding)
        table_payloads["documents"].append(doc)
        table_payloads["metadatas"].append({
            "graph_id": graph_id,
            "metric_name": metric.name,
            "caliber_names": [c.name for c in metric.calibers],
            "default_caliber": default_caliber,
            "source_import_id": source_import_id,
        })

    if table_payloads["ids"]:
        await stores.chroma.upsert(
            Config.CHROMA_METRICS_COLLECTION,
            ids=table_payloads["ids"],
            embeddings=table_payloads["embeddings"],
            documents=table_payloads["documents"],
            metadatas=table_payloads["metadatas"],
        )

    log.info("write_metrics done for %s: %d metrics", graph_id, len(metrics))
