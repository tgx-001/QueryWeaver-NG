"""成功查询历史与 CSV 下载 API。"""

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from api.auth.user_management import token_required
from api.core.pipeline import resolve_graph_name
from api.history.service import get_query_history, list_query_history, result_root
from api.routes.tokens import UNAUTHORIZED_RESPONSE


history_router = APIRouter(tags=["Query History"])


@history_router.get("", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def get_history(request: Request, graph_id: str | None = Query(default=None)):
    """列出当前用户的成功查询；可按数据库筛选。"""
    namespaced = (
        await resolve_graph_name(request.state.user_id, graph_id)
        if graph_id else None
    )
    items = await list_query_history(request.state.user_id, namespaced)
    prefix = f"{request.state.user_id}_"
    for item in items:
        if str(item.get("graph_id", "")).startswith(prefix):
            item["graph_id"] = item["graph_id"][len(prefix):]
    return {"items": items}


@history_router.get("/{history_id}", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def get_history_item(request: Request, history_id: str):
    """返回单条历史详情。"""
    item = await get_query_history(request.state.user_id, history_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Query history not found")
    item = dict(item)
    item.pop("user_id", None)
    item.pop("csv_path", None)
    item["preview"] = json.loads(item.pop("preview_json", "[]") or "[]")
    return item


@history_router.get("/{history_id}/download", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def download_history_csv(request: Request, history_id: str):
    """仅向记录所有者下载其查询结果 CSV。"""
    item = await get_query_history(request.state.user_id, history_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Query history not found")
    root = result_root()
    path = (root / str(item["csv_path"])).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Query result file not found") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Query result file not found")
    return FileResponse(
        Path(path), media_type="text/csv; charset=utf-8",
        filename=f"query-{history_id}.csv",
    )
