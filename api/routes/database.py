"""text2sql API 的数据库连接与发现路由。"""
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.auth.user_management import token_required
from api.core.connection_discovery import (
    DatabaseConnectRequest,
    DatabaseServerRequest,
    build_connection_url,
    discover_databases,
)
from api.core.schema_loader import load_database
from api.routes.tokens import UNAUTHORIZED_RESPONSE

database_router = APIRouter(tags=["Database Connection"])


class LegacyDatabaseUrlRequest(BaseModel):
    """旧客户端连接串载荷；仅作为隐藏根路径的迁移兼容。"""

    url: str

@database_router.post("/database/discover", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def discover_database_names(
    request: Request, credentials: DatabaseServerRequest,
):
    """验证服务器凭据，并返回该账户可访问的数据库名称。"""
    del request
    try:
        return {"databases": await discover_databases(credentials)}
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.warning("Database discovery failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=400,
            detail="Unable to connect or discover databases with these credentials",
        ) from exc

@database_router.post("/database", operation_id="connect_database", tags=["mcp_tool"], responses={
    401: UNAUTHORIZED_RESPONSE
})
@token_required
async def connect_database(
    request: Request,
    db_request: DatabaseConnectRequest | LegacyDatabaseUrlRequest,
):
    """
    接受结构化数据库配置并尝试连接。
    支持 PostgreSQL、MySQL 和 Snowflake。
    将进度步骤作为用分隔符分隔的一系列 JSON 消息进行流式输出。
    需要认证。
    """
    url = (
        db_request.url
        if isinstance(db_request, LegacyDatabaseUrlRequest)
        else build_connection_url(db_request)
    )
    generator = await load_database(url, request.state.user_id)
    return StreamingResponse(generator, media_type="application/json")
