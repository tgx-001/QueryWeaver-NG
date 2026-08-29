"""业务指标文件导入、审核发布与指标管理 API。"""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field

from api.auth.user_management import token_required
from api.config import Config
from api.core.errors import InvalidArgumentError
from api.core.pipeline import is_general_graph, resolve_graph_name
from api.extensions import db
from api.metrics import (
    Metric,
    create_metric_import,
    delete_metric,
    delete_metric_import,
    extract_metrics,
    get_metric_import,
    list_metric_imports,
    list_metrics,
    publish_metric_import,
    update_metric_import_preview,
    upsert_metric,
)
from api.metrics.document_parser import (
    DocumentParseError,
    UnsupportedDocumentType,
    parse_business_document,
)
from api.routes.tokens import UNAUTHORIZED_RESPONSE


metrics_router = APIRouter(tags=["Business Metrics"])


class MetricImportSummary(BaseModel):
    import_id: str
    filename: str
    content_type: str = ""
    sha256: str
    status: str
    metric_count: int
    created_at: int
    published_at: int | None = None


class MetricImportDetail(MetricImportSummary):
    metrics: list[Metric] = Field(default_factory=list)


class MetricImportListResponse(BaseModel):
    imports: list[MetricImportSummary] = Field(default_factory=list)


class MetricListResponse(BaseModel):
    metrics: list[Metric] = Field(default_factory=list)


class UpdateMetricImportRequest(BaseModel):
    metrics: list[Metric] = Field(default_factory=list)


async def _resolve_graph(request: Request, graph_id: str) -> str:
    try:
        namespaced = await resolve_graph_name(request.state.user_id, graph_id)
    except InvalidArgumentError as exc:
        raise HTTPException(status_code=400, detail="Invalid database id") from exc
    if is_general_graph(namespaced):
        raise HTTPException(status_code=403, detail="Demo databases are read-only")
    if not await db.neo4j.database_exists(namespaced):
        raise HTTPException(status_code=404, detail="Database not found")
    return namespaced


@metrics_router.post(
    "/{graph_id}/metric-imports",
    response_model=MetricImportDetail,
    status_code=status.HTTP_201_CREATED,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def upload_metric_document(
    request: Request,
    graph_id: str,
    file: UploadFile = File(...),
) -> MetricImportDetail:
    """解析业务指标文件并创建待人工审核的预览批次。"""
    namespaced = await _resolve_graph(request, graph_id)
    content = await file.read(Config.METRIC_IMPORT_MAX_BYTES + 1)
    await file.close()
    if len(content) > Config.METRIC_IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Metric document exceeds upload limit")
    if not content:
        raise HTTPException(status_code=400, detail="Metric document is empty")

    try:
        filename, text = parse_business_document(
            file.filename or "",
            content,
            max_extracted_chars=Config.METRIC_IMPORT_MAX_EXTRACTED_CHARS,
            max_archive_bytes=Config.METRIC_IMPORT_MAX_BYTES * 20,
        )
    except UnsupportedDocumentType as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except DocumentParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    metrics = await extract_metrics(text)
    item = await create_metric_import(
        namespaced,
        filename=filename,
        content_type=(file.content_type or "application/octet-stream")[:128],
        sha256=hashlib.sha256(content).hexdigest(),
        metrics=metrics,
        db=db,
    )
    return MetricImportDetail.model_validate(item)


@metrics_router.get(
    "/{graph_id}/metric-imports",
    response_model=MetricImportListResponse,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def get_metric_imports(request: Request, graph_id: str) -> MetricImportListResponse:
    namespaced = await _resolve_graph(request, graph_id)
    return MetricImportListResponse(imports=await list_metric_imports(namespaced, db=db))


@metrics_router.get(
    "/{graph_id}/metric-imports/{import_id}",
    response_model=MetricImportDetail,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def get_metric_import_preview(
    request: Request, graph_id: str, import_id: str,
) -> MetricImportDetail:
    namespaced = await _resolve_graph(request, graph_id)
    item = await get_metric_import(namespaced, import_id, db=db)
    if item is None:
        raise HTTPException(status_code=404, detail="Metric import not found")
    return MetricImportDetail.model_validate(item)


@metrics_router.put(
    "/{graph_id}/metric-imports/{import_id}",
    response_model=MetricImportDetail,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def update_metric_import(
    request: Request,
    graph_id: str,
    import_id: str,
    data: UpdateMetricImportRequest,
) -> MetricImportDetail:
    namespaced = await _resolve_graph(request, graph_id)
    item = await update_metric_import_preview(
        namespaced, import_id, data.metrics, db=db,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Metric import not found")
    if item["status"] == "published":
        raise HTTPException(status_code=409, detail="Published imports cannot be edited")
    return MetricImportDetail.model_validate(item)


@metrics_router.post(
    "/{graph_id}/metric-imports/{import_id}/publish",
    response_model=MetricImportDetail,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def publish_metric_import_preview(
    request: Request, graph_id: str, import_id: str,
) -> MetricImportDetail:
    namespaced = await _resolve_graph(request, graph_id)
    item = await publish_metric_import(namespaced, import_id, db=db)
    if item is None:
        raise HTTPException(status_code=404, detail="Metric import not found")
    if not item["metrics"]:
        raise HTTPException(status_code=409, detail="Import contains no metrics to publish")
    return MetricImportDetail.model_validate(item)


@metrics_router.delete(
    "/{graph_id}/metric-imports/{import_id}",
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def remove_metric_import(request: Request, graph_id: str, import_id: str) -> dict[str, bool]:
    namespaced = await _resolve_graph(request, graph_id)
    outcome = await delete_metric_import(namespaced, import_id, db=db)
    if outcome is None:
        raise HTTPException(status_code=404, detail="Metric import not found")
    if outcome == "published":
        raise HTTPException(status_code=409, detail="Published imports are retained for audit")
    return {"deleted": True}


@metrics_router.get(
    "/{graph_id}/metrics",
    response_model=MetricListResponse,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def get_published_metrics(request: Request, graph_id: str) -> MetricListResponse:
    namespaced = await _resolve_graph(request, graph_id)
    return MetricListResponse(metrics=await list_metrics(namespaced, db=db))


@metrics_router.put(
    "/{graph_id}/metrics/{metric_name}",
    response_model=Metric,
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def update_published_metric(
    request: Request, graph_id: str, metric_name: str, metric: Metric,
) -> Metric:
    namespaced = await _resolve_graph(request, graph_id)
    if metric.name != metric_name:
        raise HTTPException(status_code=400, detail="Metric name must match the URL")
    return await upsert_metric(namespaced, metric, db=db)


@metrics_router.delete(
    "/{graph_id}/metrics/{metric_name}",
    responses={401: UNAUTHORIZED_RESPONSE},
)
@token_required
async def remove_published_metric(
    request: Request, graph_id: str, metric_name: str,
) -> dict[str, bool]:
    namespaced = await _resolve_graph(request, graph_id)
    if not await delete_metric(namespaced, metric_name, db=db):
        raise HTTPException(status_code=404, detail="Metric not found")
    return {"deleted": True}
