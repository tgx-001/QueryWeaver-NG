"""查询历史与结果文件持久化。"""

from api.history.service import get_query_history, list_query_history, save_query_history

__all__ = ["get_query_history", "list_query_history", "save_query_history"]
