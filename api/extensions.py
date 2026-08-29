"""双存储层的服务端单例。

在导入时创建一个 Neo4j 驱动（惰性连接）和一个 Chroma 客户端。
捆绑的 :data:`db` 是一个 :class:`~api.storage.Stores` 句柄，
当没有显式传入句柄时，路由处理器使用它。
"""

from api.storage.chroma_store import ChromaStore
from api.storage.neo4j_store import Neo4jStore
from api.storage.stores import Stores

neo4j = Neo4jStore()
chroma = ChromaStore()

db = Stores(neo4j=neo4j, chroma=chroma)
