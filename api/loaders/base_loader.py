"""基础加载器模块，提供数据加载器的抽象基类。"""

from abc import ABC, abstractmethod
from typing import AsyncGenerator, List, Any, TYPE_CHECKING


class QueryRows(list):
    """兼容 list 的查询结果，携带受限拉取的元数据。"""

    def __init__(self, rows=(), *, truncated: bool = False, row_limit: int | None = None):
        super().__init__(rows)
        self.truncated = truncated
        self.row_limit = row_limit


class BaseLoader(ABC):
    """数据加载器的抽象基类。"""

    @staticmethod
    @abstractmethod
    async def load(
        _graph_id: str,
        _data,
        db=None,
        *,
        target_graph_id: str | None = None,
        replace_existing: bool = False,
    ) -> AsyncGenerator[tuple[bool, str], None]:
        """
        将图形数据加载到数据库中。
        任何子类都必须实现此方法。
        """
        # 此方法旨在由子类以异步生成器（使用 `yield`）的形式实现。
        # 在 `if TYPE_CHECKING` 块内包含 `yield` 可使该函数对于静态类型检查器
        # （如 mypy）而言是一个异步生成器，同时在运行时不做任何事。
        if TYPE_CHECKING:  # pragma: no cover - only for type checking
            yield True, ""

    @staticmethod
    @abstractmethod
    def _execute_sample_query(
        cursor, table_name: str, col_name: str, sample_size: int = 3
    ) -> List[Any]:
        """
        执行查询以获取某列的随机样本值。

        参数:
            cursor: 数据库游标
            table_name: 表名
            col_name: 列名
            sample_size: 要获取的随机样本数量（默认值：3）

        返回:
            样本值的列表
        """

    @classmethod
    def extract_sample_values_for_column(
        cls, cursor, table_name: str, col_name: str, sample_size: int = 3
    ) -> List[Any]:
        """
        获取某列的随机样本值，以提供均衡的描述。

        参数:
            cursor: 数据库游标
            table_name: 表名
            col_name: 列名
            sample_size: 要获取的随机样本数量（默认值：3）

        返回:
            样本值（已转换为字符串）的列表；无样本时返回空列表
        """
        # 使用数据库特有的实现获取样本值
        sample_values = cls._execute_sample_query(cursor, table_name, col_name, sample_size)

        if sample_values:
            # 检查第一个值的类型，以避免 dict/bytes 之类的对象
            first_val = sample_values[0]
            if isinstance(first_val, (str, int, float)):
                return [str(v) for v in sample_values]

        return []
