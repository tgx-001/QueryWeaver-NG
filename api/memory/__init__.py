"""QueryWeaver-NG 内存包，带可选的 Graphiti 集成。"""

from .validated_memory import (
    InMemoryValidatedExampleStore,
    ValidatedExample,
    ValidatedExampleMemory,
    ValidatedExampleStore,
    ValidatedMemoryPolicyError,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .memory_tool import MemoryTool

__all__ = [
    "MemoryTool",
    "InMemoryValidatedExampleStore",
    "ValidatedExample",
    "ValidatedExampleMemory",
    "ValidatedExampleStore",
    "ValidatedMemoryPolicyError",
]


def __getattr__(name: str):
    """仅在实际使用内存时才加载基于 Graphiti 的组件。"""
    if name == "MemoryTool":
        from .memory_tool import MemoryTool  # pylint: disable=import-outside-toplevel
        return MemoryTool
    raise AttributeError(name)
