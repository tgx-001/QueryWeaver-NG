"""解析双存储句柄，回退到服务端单例。

核心 text2sql 函数接受一个可选的 ``db`` 参数，以便 SDK/测试
能够注入自己的 ``Stores``（Neo4j + Chroma），而无需改动进程
级全局变量。当 ``db`` 为 None 时，我们延迟导入 ``api.extensions``
中的模块级单例。导入被推迟，因此总是显式传入句柄的调用方
永远不会触发 ``api.extensions`` 在导入时创建客户端。
"""

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from api.storage import Stores


def resolve_stores(db: Optional["Stores"] = None) -> "Stores":
    """返回给定的 ``Stores`` 句柄，或延迟导入服务器默认实例。"""
    if db is not None:
        return db
    # pylint: disable=import-outside-toplevel
    from api.extensions import db as _default_stores
    return _default_stores


# 向后兼容的别名：QueryWeaver 曾将该句柄称为 ``db``，并使用
# ``resolve_db``。NG 保留参数名，但解析为一个 ``Stores`` 组合。
resolve_db = resolve_stores
