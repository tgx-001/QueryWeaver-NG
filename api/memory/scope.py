"""面向租户作用域的内存标识符与 Chroma 过滤器的纯辅助函数。

此模块刻意不引入 Graphiti/OpenAI 导入，因此即使在没有安装 ``memory``
extra 的仅 SDK 安装环境中，schema 生命周期代码也能清理内存记录。
"""

import hashlib


def memory_group_id(user_id: str, graph_id: str) -> str:
    """返回一个稳定、隐私友好的 Graphiti group id。"""
    digest = hashlib.sha256(f"{user_id}\x00{graph_id}".encode("utf-8")).hexdigest()
    return f"qw-memory-{digest[:32]}"


def query_memory_filter(user_id: str, graph_id: str) -> dict:
    """返回单个用户/数据库内存作用域的 Chroma metadata 过滤器。"""
    return {
        "$and": [
            {"graph_id": {"$eq": graph_id}},
            {"user_id": {"$eq": user_id}},
        ]
    }

