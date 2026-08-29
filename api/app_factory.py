"""QueryWeaver-NG FastAPI 应用的应用工厂。

后端优先：这里不接入 FastMCP 服务器表面。启动时校验
Neo4j 连通性、创建 schema 图约束，并初始化
四个 Chroma collection。
"""

import hmac
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from api.auth.oauth_handlers import setup_oauth_handlers
from api.auth.user_management import SECRET_KEY
from api.config import Config
from api.extensions import db
from api.routes.auth import auth_router, init_auth
from api.routes.graphs import graphs_router
from api.routes.database import database_router
from api.routes.tokens import tokens_router
from api.routes.settings import settings_router
from api.routes.meta import meta_router, app_version
from api.routes.metrics import metrics_router
from api.routes.history import history_router

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)


class SecurityMiddleware(BaseHTTPMiddleware):  # pylint: disable=too-few-public-methods
    """安全检查中间件（HSTS 头）。"""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains; preload"
        )
        return response


def _is_secure_request(request: Request) -> bool:
    """判断请求是否通过 HTTPS。"""
    forwarded_proto = request.headers.get("x-forwarded-proto")
    if forwarded_proto:
        return forwarded_proto.split(",")[0].strip().lower() == "https"
    return request.url.scheme == "https"


class CSRFMiddleware(BaseHTTPMiddleware):  # pylint: disable=too-few-public-methods
    """双提交 Cookie CSRF 防护。"""

    SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
    CSRF_COOKIE = "csrf_token"
    CSRF_HEADER = "x-csrf-token"
    EXEMPT_PREFIXES = (
        "/login/", "/signup/",
        "/api/v1/login/", "/api/v1/signup/",
        "/mcp",
    )
    CSRF_COOKIE_MAX_AGE = 60 * 60 * 24 * 14

    async def dispatch(self, request: Request, call_next):
        if (
            request.method not in self.SAFE_METHODS
            and not request.url.path.startswith(self.EXEMPT_PREFIXES)
            and not request.headers.get("authorization", "").lower().startswith("bearer ")
        ):
            cookie_token = request.cookies.get(self.CSRF_COOKIE)
            header_token = request.headers.get(self.CSRF_HEADER)
            if (
                not cookie_token
                or not header_token
                or not hmac.compare_digest(cookie_token, header_token)
            ):
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "CSRF token missing or invalid"},
                )
                self._ensure_csrf_cookie(request, response)
                return response

        response = await call_next(request)
        self._ensure_csrf_cookie(request, response)
        return response

    def _ensure_csrf_cookie(self, request: Request, response):
        if not request.cookies.get(self.CSRF_COOKIE):
            token = secrets.token_urlsafe(32)
            response.set_cookie(
                key=self.CSRF_COOKIE,
                value=token,
                httponly=False,
                samesite="lax",
                secure=_is_secure_request(request),
                path="/",
                max_age=self.CSRF_COOKIE_MAX_AGE,
            )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """校验 Neo4j 连通性并创建 schema 约束与 collection。"""
    await db.neo4j.verify()
    await db.neo4j.ensure_constraints()
    for collection in (
        Config.CHROMA_TABLES_COLLECTION,
        Config.CHROMA_COLUMNS_COLLECTION,
        Config.CHROMA_QUERY_MEMORIES_COLLECTION,
        Config.CHROMA_METRICS_COLLECTION,
    ):
        await db.chroma.get_or_create_collection(collection)
    logging.info("QueryWeaver-NG startup complete (Neo4j + Chroma ready)")
    yield
    await db.neo4j.close()


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用。"""
    app = FastAPI(
        title="QueryWeaver-NG",
        version=app_version(),
        description="Text2SQL with Neo4j graph + Chroma vector storage and dynamic re-planning",
        lifespan=lifespan,
    )

    # `/api/v1` 是浏览器和新客户端的稳定接口面。旧根路径保留为
    # 不出现在 OpenAPI 中的兼容入口，避免一次性破坏已有调用方。
    api_v1 = "/api/v1"
    app.include_router(auth_router, prefix=api_v1)
    app.include_router(graphs_router, prefix=f"{api_v1}/graphs")
    app.include_router(metrics_router, prefix=f"{api_v1}/graphs")
    app.include_router(database_router, prefix=api_v1)
    app.include_router(tokens_router, prefix=f"{api_v1}/tokens")
    app.include_router(settings_router, prefix=f"{api_v1}/settings")
    app.include_router(meta_router, prefix=api_v1)
    app.include_router(history_router, prefix=f"{api_v1}/history")

    app.include_router(auth_router, include_in_schema=False)
    app.include_router(graphs_router, prefix="/graphs", include_in_schema=False)
    app.include_router(database_router, include_in_schema=False)
    app.include_router(tokens_router, prefix="/tokens", include_in_schema=False)
    app.include_router(settings_router, prefix="/settings", include_in_schema=False)
    app.include_router(meta_router, include_in_schema=False)
    app.include_router(history_router, prefix="/history", include_in_schema=False)

    # Vite 生产构建由根路由返回 index.html；静态资源单独挂载。
    frontend_assets = Path(__file__).resolve().parents[1] / "app" / "dist" / "assets"
    if frontend_assets.exists():
        app.mount("/assets", StaticFiles(directory=frontend_assets), name="frontend-assets")

    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")
    app.add_middleware(
        SessionMiddleware,
        secret_key=SECRET_KEY,
        same_site="lax",
        https_only=Config.SESSION_HTTPS_ONLY,
        max_age=60 * 60 * 24 * 14,
    )
    app.add_middleware(SecurityMiddleware)
    app.add_middleware(CSRFMiddleware)

    init_auth(app)
    setup_oauth_handlers(app, app.state.oauth)

    @app.get("/health", include_in_schema=False)
    async def health():
        """存活/就绪探针。"""
        return JSONResponse({
            "status": "ok",
            "neo4j": True,
            "chroma": db.chroma.heartbeat(),
        })

    @app.exception_handler(Exception)
    async def handle_oauth_error(request: Request, exc: Exception):  # pylint: disable=unused-argument
        if isinstance(exc, HTTPException):
            raise exc
        raise exc

    return app
