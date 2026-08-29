"""text2sql API 的路由模块。"""

# text2sql API 的路由模块

from .auth import auth_router
from .graphs import graphs_router
from .database import database_router
from .metrics import metrics_router
from .history import history_router

__all__ = ["auth_router", "graphs_router", "database_router", "metrics_router", "history_router"]
