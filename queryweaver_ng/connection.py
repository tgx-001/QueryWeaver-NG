"""QueryWeaver-NG SDK 的双存储连接管理。

将 Neo4j 驱动和 Chroma 客户端捆绑成单个 ``Stores`` 句柄，注入核心流水线
（M7：支持双存储句柄注入的非流式 SDK）。
"""

from typing import Optional

from api.storage.chroma_store import ChromaStore
from api.storage.neo4j_store import Neo4jStore
from api.storage.stores import Stores


class StoresConnection:
    """管理 SDK 的 Neo4j + Chroma 生命周期。"""

    def __init__(
        self,
        neo4j_uri: Optional[str] = None,
        neo4j_user: Optional[str] = None,
        neo4j_password: Optional[str] = None,
        chroma_mode: Optional[str] = None,
        chroma_path: Optional[str] = None,
        chroma_host: Optional[str] = None,
        chroma_port: Optional[int] = None,
    ):
        self._neo4j = Neo4jStore(
            uri=neo4j_uri, user=neo4j_user, password=neo4j_password,
        )
        self._chroma = ChromaStore(
            mode=chroma_mode, path=chroma_path, host=chroma_host, port=chroma_port,
        )
        self._stores = Stores(neo4j=self._neo4j, chroma=self._chroma)
        self._closed = False

    @property
    def db(self) -> Stores:
        """当前 SDK 实例的双存储句柄。"""
        if self._closed:
            raise RuntimeError("StoresConnection is closed; create a new QueryWeaver instance")
        return self._stores

    @classmethod
    def from_env(cls) -> "StoresConnection":
        """根据环境变量（Config 默认值）创建连接。"""
        return cls()

    async def close(self) -> None:
        """关闭 Neo4j 驱动（Chroma 没有需要关闭的持久连接）。"""
        if self._closed:
            return
        await self._neo4j.close()
        self._closed = True
