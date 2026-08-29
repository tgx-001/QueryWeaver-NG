"""QueryWeaver API 的公开元数据路由（/version）。

该端点有意不做认证，以便前端在登录前即可读取版本信息。
"""

from fastapi import APIRouter

# 路由器
meta_router = APIRouter(tags=["Meta"])

__version__ = "0.1.0"


def app_version() -> str:
    """返回正在运行的 QueryWeaver-NG 版本。"""
    return __version__


@meta_router.get("/version")
async def get_version() -> dict[str, str]:
    """返回应用名称与版本的公开端点。"""
    return {"name": "queryweaver-ng", "version": app_version()}
