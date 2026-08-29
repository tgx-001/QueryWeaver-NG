"""随管线以 ``db`` 参数形式传递的双存储句柄。

QueryWeaver-NG 将存储拆分为 Neo4j（图形）和 Chroma（向量）。管线函数接受
可选的 ``db`` 句柄保持既有管线函数的可注入形态，但其类型现为
:class:`Stores`，它同时捆绑了两个适配器。当 ``db`` 为
``None`` 时，会从 ``api.extensions`` 惰性解析服务端的单例。

上层（``agents/``、``graph.py``、``memory/``）仅依赖此适配层，绝不直接
导入 Neo4j/Chroma 客户端。
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from api.storage.neo4j_store import Neo4jStore
    from api.storage.chroma_store import ChromaStore


@dataclass
class Stores:
    """将 Neo4j 与 Chroma 适配器捆绑为单个可注入的句柄。"""

    neo4j: "Neo4jStore"
    chroma: "ChromaStore"


def make_stores(neo4j, chroma) -> "Stores":
    """便捷构造函数。"""
    return Stores(neo4j=neo4j, chroma=chroma)
