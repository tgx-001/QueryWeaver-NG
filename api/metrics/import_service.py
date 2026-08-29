"""业务指标导入批次的预览、发布和管理。"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from api.config import Config
from api.core.db_resolver import resolve_stores
from api.metrics.models import Metric
from api.metrics.store import _metric_id, write_metrics


def _metrics_json(metrics: list[Metric]) -> str:
    return json.dumps([metric.model_dump() for metric in metrics], ensure_ascii=False)


def _parse_metrics(value: str) -> list[Metric]:
    try:
        raw = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return [Metric.model_validate(item) for item in raw if isinstance(item, dict)]


def _normalize_import(row: dict[str, Any], *, include_metrics: bool) -> dict[str, Any]:
    result = {
        "import_id": row.get("import_id", ""),
        "filename": row.get("filename", ""),
        "content_type": row.get("content_type", ""),
        "sha256": row.get("sha256", ""),
        "status": row.get("status", "preview"),
        "metric_count": int(row.get("metric_count") or 0),
        "created_at": int(row.get("created_at") or 0),
        "published_at": row.get("published_at"),
    }
    if include_metrics:
        result["metrics"] = _parse_metrics(row.get("metrics_json", "[]"))
    return result


async def create_metric_import(  # pylint: disable=too-many-arguments
    graph_id: str,
    *,
    filename: str,
    content_type: str,
    sha256: str,
    metrics: list[Metric],
    db=None,
) -> dict[str, Any]:
    """持久化一个待审核的指标导入批次。"""
    stores = resolve_stores(db)
    import_id = uuid.uuid4().hex
    created_at = int(time.time() * 1000)
    serialized = _metrics_json(metrics)
    await stores.neo4j.run(
        """
        CREATE (i:MetricImport {
            graph_id: $graph_id, import_id: $import_id, filename: $filename,
            content_type: $content_type, sha256: $sha256, status: 'preview',
            metric_count: $metric_count, metrics_json: $metrics_json,
            created_at: $created_at
        })
        """,
        graph_id=graph_id,
        import_id=import_id,
        filename=filename,
        content_type=content_type,
        sha256=sha256,
        metric_count=len(metrics),
        metrics_json=serialized,
        created_at=created_at,
    )
    return {
        "import_id": import_id,
        "filename": filename,
        "content_type": content_type,
        "sha256": sha256,
        "status": "preview",
        "metric_count": len(metrics),
        "created_at": created_at,
        "published_at": None,
        "metrics": metrics,
    }


async def get_metric_import(graph_id: str, import_id: str, db=None) -> dict[str, Any] | None:
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        """
        MATCH (i:MetricImport {graph_id: $graph_id, import_id: $import_id})
        RETURN i.import_id AS import_id, i.filename AS filename,
               i.content_type AS content_type, i.sha256 AS sha256,
               i.status AS status, i.metric_count AS metric_count,
               i.metrics_json AS metrics_json, i.created_at AS created_at,
               i.published_at AS published_at
        """,
        graph_id=graph_id,
        import_id=import_id,
    )
    return _normalize_import(records[0], include_metrics=True) if records else None


async def list_metric_imports(graph_id: str, db=None) -> list[dict[str, Any]]:
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        """
        MATCH (i:MetricImport {graph_id: $graph_id})
        RETURN i.import_id AS import_id, i.filename AS filename,
               i.content_type AS content_type, i.sha256 AS sha256,
               i.status AS status, i.metric_count AS metric_count,
               i.created_at AS created_at, i.published_at AS published_at
        ORDER BY i.created_at DESC
        """,
        graph_id=graph_id,
    )
    return [_normalize_import(row, include_metrics=False) for row in records]


async def publish_metric_import(graph_id: str, import_id: str, db=None) -> dict[str, Any] | None:
    """审核确认后将草稿指标写入正式双存储。"""
    stores = resolve_stores(db)
    item = await get_metric_import(graph_id, import_id, db=stores)
    if item is None:
        return None
    if item["status"] != "published":
        if not item["metrics"]:
            return item
        await write_metrics(
            graph_id,
            item["metrics"],
            db=stores,
            source_import_id=import_id,
        )
        published_at = int(time.time() * 1000)
        await stores.neo4j.run(
            """
            MATCH (i:MetricImport {graph_id: $graph_id, import_id: $import_id})
            SET i.status = 'published', i.published_at = $published_at
            """,
            graph_id=graph_id,
            import_id=import_id,
            published_at=published_at,
        )
        item["status"] = "published"
        item["published_at"] = published_at
    return item


async def update_metric_import_preview(
    graph_id: str,
    import_id: str,
    metrics: list[Metric],
    db=None,
) -> dict[str, Any] | None:
    """保存人工修订后的预览；已发布批次不可再修改。"""
    stores = resolve_stores(db)
    item = await get_metric_import(graph_id, import_id, db=stores)
    if item is None:
        return None
    if item["status"] == "published":
        return item
    await stores.neo4j.run(
        """
        MATCH (i:MetricImport {graph_id: $graph_id, import_id: $import_id})
        SET i.metrics_json = $metrics_json, i.metric_count = $metric_count
        """,
        graph_id=graph_id,
        import_id=import_id,
        metrics_json=_metrics_json(metrics),
        metric_count=len(metrics),
    )
    item["metrics"] = metrics
    item["metric_count"] = len(metrics)
    return item


async def delete_metric_import(graph_id: str, import_id: str, db=None) -> str | None:
    """删除预览批次；已发布批次保留作为审计记录。"""
    stores = resolve_stores(db)
    item = await get_metric_import(graph_id, import_id, db=stores)
    if item is None:
        return None
    if item["status"] == "published":
        return "published"
    await stores.neo4j.run(
        "MATCH (i:MetricImport {graph_id: $graph_id, import_id: $import_id}) DETACH DELETE i",
        graph_id=graph_id,
        import_id=import_id,
    )
    return "deleted"


async def list_metrics(graph_id: str, db=None) -> list[Metric]:
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        """
        MATCH (m:Metric {graph_id: $graph_id})
        OPTIONAL MATCH (m)-[:HAS_CALIBER]->(cal:MetricCaliber {graph_id: $graph_id})
        RETURN m.name AS name, m.description AS description,
               m.synonyms AS synonyms, m.default_caliber AS default_caliber,
               collect(CASE WHEN cal.name IS NOT NULL THEN
                   {name: cal.name, definition: cal.definition, formula: cal.formula,
                    sql_template: cal.sql_template, referenced_columns: cal.referenced_columns,
                    is_default: cal.is_default} END) AS calibers
        ORDER BY m.name
        """,
        graph_id=graph_id,
    )
    result = []
    for row in records:
        result.append(Metric(
            name=row.get("name", ""),
            description=row.get("description", ""),
            synonyms=row.get("synonyms") or [],
            default_caliber=row.get("default_caliber") or None,
            calibers=[cal for cal in (row.get("calibers") or []) if cal and cal.get("name")],
        ))
    return result


async def upsert_metric(graph_id: str, metric: Metric, db=None) -> Metric:
    await write_metrics(graph_id, [metric], db=db, source_import_id="manual")
    return metric


async def delete_metric(graph_id: str, metric_name: str, db=None) -> bool:
    stores = resolve_stores(db)
    records = await stores.neo4j.run(
        """
        MATCH (m:Metric {graph_id: $graph_id, name: $metric_name})
        OPTIONAL MATCH (m)-[:HAS_CALIBER]->(c:MetricCaliber {graph_id: $graph_id})
        WITH m, collect(c) AS calibers
        FOREACH (c IN calibers | DETACH DELETE c)
        DETACH DELETE m
        RETURN 1 AS deleted
        """,
        graph_id=graph_id,
        metric_name=metric_name,
    )
    if records:
        await stores.chroma.delete_ids(
            Config.CHROMA_METRICS_COLLECTION,
            [f"{graph_id}::{_metric_id(metric_name)}"],
        )
        return True
    return False
