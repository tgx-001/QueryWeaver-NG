"""指标检索与提示上下文格式化（见 docs/11-metrics-layer.md）。

检索过程零 LLM 参与：对查询进行嵌入，从 Chroma 召回候选指标，
再从 Neo4j 读回这些指标的结构化定义（口径/公式）。
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from api.config import Config
from api.core.db_resolver import resolve_stores

log = logging.getLogger(__name__)


async def _embed_query(query: str) -> list[float]:
    def _do() -> list:
        return Config.EMBEDDING_MODEL.embed(query)
    result = await asyncio.to_thread(_do)
    return result[0]


async def find_metrics(
    graph_id: str,
    query: str,
    db=None,
    top_k: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """召回相关指标，并返回它们的结构化定义。

    返回指标字典列表：
    ``{name, description, synonyms, default_caliber, calibers: [{name, ...}]}``。
    当没有匹配项或发生任何检索错误时返回空列表（优雅降级）。
    """
    top_k = top_k or Config.METRIC_TOP_K
    stores = resolve_stores(db)

    try:
        embedding = await _embed_query(query)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Metric query embedding failed (%s); returning empty", exc)
        return []

    try:
        res = await stores.chroma.query(
            Config.CHROMA_METRICS_COLLECTION,
            query_embeddings=[embedding],
            n_results=top_k,
            where={"graph_id": graph_id},
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Metric vector recall failed (%s); returning empty", exc)
        return []

    names: List[str] = []
    for meta_batch in res.get("metadatas", []):
        for meta in meta_batch or []:
            if meta and meta.get("metric_name") and meta["metric_name"] not in names:
                names.append(meta["metric_name"])

    if not names:
        return []

    try:
        records = await stores.neo4j.run(
            """
            MATCH (m:Metric {graph_id: $graph_id})
            WHERE m.name IN $names
            OPTIONAL MATCH (m)-[:HAS_CALIBER]->(cal:MetricCaliber {graph_id: $graph_id})
            RETURN m.name AS name, m.description AS description, m.synonyms AS synonyms,
                   m.default_caliber AS default_caliber,
                   collect(CASE WHEN cal.name IS NOT NULL THEN
                       {name: cal.name, definition: cal.definition, formula: cal.formula,
                        sql_template: cal.sql_template, referenced_columns: cal.referenced_columns,
                        is_default: cal.is_default} END) AS calibers
            ORDER BY m.name
            """,
            graph_id=graph_id,
            names=names,
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        log.warning("Metric graph fetch failed (%s); returning empty", exc)
        return []

    metrics = []
    for r in records:
        calibers = [c for c in (r.get("calibers") or []) if isinstance(c, dict) and c.get("name")]
        metrics.append({
            "name": r.get("name"),
            "description": r.get("description", ""),
            "synonyms": r.get("synonyms") or [],
            "default_caliber": r.get("default_caliber") or None,
            "calibers": calibers,
        })
    return metrics


def format_metric_context(metrics: List[Dict[str, Any]]) -> Optional[str]:
    """将指标定义渲染为 ``<metric_context>`` 提示块。"""
    if not metrics:
        return None

    lines = [
        "<metric_context>",
        "The following BUSINESS METRIC definitions are authoritative domain knowledge. "
        "Prefer them over guessing. A metric may have multiple calibers (口径). "
        "Use the default caliber when one exists and the question does not specify. "
        "If there is NO default and the question is ambiguous about which caliber, "
        "do NOT guess — set \"is_sql_translatable\" to false and list the caliber "
        "choices in \"missing_information\"/\"ambiguities\".",
        "",
    ]

    for metric in metrics:
        synonyms = f"  [synonyms: {', '.join(metric.get('synonyms') or [])}]" if metric.get("synonyms") else ""
        lines.append(f"- {metric['name']}{synonyms}")
        if metric.get("description"):
            lines.append(f"  定义: {metric['description']}")
        default = metric.get("default_caliber")
        if default:
            lines.append(f"  默认口径: {default}")
        for i, cal in enumerate(metric.get("calibers") or [], 1):
            lines.append(f"  口径{i}「{cal.get('name', '')}」: {cal.get('definition', '')}")
            if cal.get("formula"):
                lines.append(f"      公式: {cal.get('formula')}")
            if cal.get("sql_template"):
                lines.append(f"      SQL: {cal.get('sql_template')}")
            if cal.get("referenced_columns"):
                lines.append(f"      引用: {', '.join(cal.get('referenced_columns'))}")
            if cal.get("is_default"):
                lines.append(f"      (默认)")
        lines.append("")

    lines.append("</metric_context>")
    return "\n".join(lines)
