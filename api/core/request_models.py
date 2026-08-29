"""核心 text2sql API 所接受的请求数据类。

从 ``result_models`` 中拆分出来，使请求/响应的意图保持区分。
``queryweaver.models`` 为 SDK 的公共接口重新导出这些类。
"""

from dataclasses import dataclass, field


@dataclass
class QueryRequest:  # pylint: disable=too-many-instance-attributes
    """查询操作的请求参数。"""

    question: str
    """要转换为 SQL 的自然语言问题。"""

    chat_history: list[str] = field(default_factory=list)
    """会话中先前的问题，用于上下文。"""

    result_history: list[str] = field(default_factory=list)
    """先前的结果，用于上下文。"""

    instructions: str | None = None
    """查询生成的附加指令。"""

    use_user_rules: bool = True
    """是否应用数据库中的用户自定义规则。"""

    use_memory: bool = False
    """是否使用长期记忆作为上下文。"""

    custom_api_key: str | None = None
    """每次请求对 LLM API 密钥的覆盖项。回退到环境配置。"""

    custom_model: str | None = None
    """每次请求对 LLM 原始模型 ID 的覆盖项。"""

    request_id: str | None = None
    """可选的跨服务关联 ID；未提供时由核心管线生成。"""

    conversation_id: str | None = None
    """可选的会话关联 ID。"""
