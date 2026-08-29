"""核心 text2sql API 返回的结果数据类。

保留在 ``api.core`` 中，使服务端代码与 SDK 包依赖同一套定义。
``queryweaver.models`` 为 SDK 的公共接口重新导出这些类。
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class QueryMetadata:
    """查询执行的元数据。"""

    confidence: float = 0.0
    """生成的 SQL 查询的置信度分数（0-1）。"""

    execution_time: float = 0.0
    """总执行时间（秒）。"""

    is_valid: bool = True
    """查询是否被成功转换为有效的 SQL。"""

    is_destructive: bool = False
    """该查询是否是破坏性操作（INSERT/UPDATE/DELETE/DROP）。"""

    requires_confirmation: bool = False
    """该操作在执行前是否要求用户确认。"""

    replanning_rounds: int = 0
    """执行过的补充 schema 重新探索轮次数量。"""

    supplementary_tables: list = field(default_factory=list)
    """由重新规划循环添加到 schema 中的表名。"""

    result_truncated: bool = False
    """数据库返回的行数是否超过了配置的载荷上限。"""

    result_row_limit: Optional[int] = None
    """结果截断生效时配置的行数上限。"""

    request_id: Optional[str] = None
    """本次查询的关联 ID；旧调用方可忽略。"""

    stage_timings: dict[str, float] = field(default_factory=dict)
    """阶段耗时（毫秒），键名为稳定的管线阶段名称。"""

    warnings: list[str] = field(default_factory=list)
    """不影响查询完成的可观测性或治理告警。"""

    sql_governance: dict[str, Any] = field(default_factory=dict)
    """SQL governance 元数据；不包含 SQL 原文或连接信息。"""

    initial_error_code: Optional[str] = None
    """首次 SQL 执行失败的稳定错误码（如有）。"""

    healer_error_code: Optional[str] = None
    """Healer 最终失败的稳定错误码（如有）。"""

    execution_error_code: Optional[str] = None
    """兼容字段：本次最终执行错误码。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class QueryAnalysis:
    """查询处理的分析信息。"""

    missing_information: str = ""
    """任何为完整回答该查询而缺失的信息。"""

    ambiguities: str = ""
    """在用户问题中检测到的任何歧义。"""

    explanation: str = ""
    """对 SQL 查询逻辑的解释。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class QueryResult:
    """text-to-SQL 查询执行的结果。"""

    sql_query: str
    """生成的 SQL 查询。"""

    results: list[dict[str, Any]]
    """以行字典列表形式呈现的查询执行结果。"""

    ai_response: str
    """总结结果的人类可读 AI 生成响应。"""

    metadata: QueryMetadata = field(default_factory=QueryMetadata)
    """查询执行的元数据（置信度、耗时、标志位）。"""

    analysis: QueryAnalysis = field(default_factory=QueryAnalysis)
    """查询分析信息（缺失信息、歧义、解释）。"""

    error_message: Optional[str] = None
    """执行错误（如有）。成功时为 None。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为扁平结构的字典，以保持兼容性。"""
        result = {
            "sql_query": self.sql_query,
            "results": self.results,
            "ai_response": self.ai_response,
            "error_message": self.error_message,
        }
        result.update(self.metadata.to_dict())
        result.update(self.analysis.to_dict())
        return result

    # 兼容性属性，使调用方能够平铺读取 metadata/analysis 字段。
    @property
    def confidence(self) -> float:
        """生成的 SQL 查询的置信度分数（0-1）。"""
        return self.metadata.confidence

    @property
    def execution_time(self) -> float:
        """总执行时间（秒）。"""
        return self.metadata.execution_time

    @property
    def is_valid(self) -> bool:
        """查询是否被成功转换为有效的 SQL。"""
        return self.metadata.is_valid

    @property
    def is_destructive(self) -> bool:
        """该查询是否是破坏性操作。"""
        return self.metadata.is_destructive

    @property
    def requires_confirmation(self) -> bool:
        """该操作是否要求用户确认。"""
        return self.metadata.requires_confirmation

    @property
    def replanning_rounds(self) -> int:
        """执行过的补充 schema 重新探索轮次数量。"""
        return self.metadata.replanning_rounds

    @property
    def supplementary_tables(self) -> list:
        """由重新规划循环添加到 schema 中的表名。"""
        return self.metadata.supplementary_tables

    @property
    def result_truncated(self) -> bool:
        """结果载荷是否被截断。"""
        return self.metadata.result_truncated

    @property
    def result_row_limit(self) -> Optional[int]:
        """若已配置，返回的最大返回行数。"""
        return self.metadata.result_row_limit

    @property
    def request_id(self) -> Optional[str]:
        """本次查询的关联 ID。"""
        return self.metadata.request_id

    @property
    def stage_timings(self) -> dict[str, float]:
        """阶段耗时（毫秒）。"""
        return self.metadata.stage_timings

    @property
    def warnings(self) -> list[str]:
        """不影响查询结果的告警。"""
        return self.metadata.warnings

    @property
    def sql_governance(self) -> dict[str, Any]:
        """SQL governance 元数据。"""
        return self.metadata.sql_governance

    @property
    def initial_error_code(self) -> Optional[str]:
        """首次 SQL 执行失败的稳定错误码。"""
        return self.metadata.initial_error_code

    @property
    def healer_error_code(self) -> Optional[str]:
        """Healer 最终失败的稳定错误码。"""
        return self.metadata.healer_error_code

    @property
    def execution_error_code(self) -> Optional[str]:
        """兼容字段：本次最终执行错误码。"""
        return self.metadata.execution_error_code

    @property
    def missing_information(self) -> str:
        """任何为完整回答该查询而缺失的信息。"""
        return self.analysis.missing_information

    @property
    def ambiguities(self) -> str:
        """在用户问题中检测到的任何歧义。"""
        return self.analysis.ambiguities

    @property
    def explanation(self) -> str:
        """对 SQL 查询逻辑的解释。"""
        return self.analysis.explanation


@dataclass
class SchemaResult:
    """数据库 schema 的表示。"""

    nodes: list[dict[str, Any]]
    """schema 中的表，每个都带有 id、name 和 columns。"""

    links: list[dict[str, str]]
    """表之间的外键关系。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class DatabaseConnection:
    """连接数据库的结果。"""

    database_id: str
    """所连接数据库的标识符。"""

    success: bool
    """连接与 schema 加载是否成功。"""

    tables_loaded: int = 0
    """加载到 schema 图中的表数量。"""

    message: str = ""
    """状态消息或错误描述。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class RefreshResult:
    """刷新数据库 schema 的结果。"""

    success: bool
    """schema 刷新是否成功。"""

    message: str = ""
    """状态消息或错误描述。"""

    def to_dict(self) -> dict[str, Any]:
        """转换为字典。"""
        return asdict(self)


@dataclass
class ChatMessage:
    """会话历史中的一条消息。"""

    question: str
    """用户的问题。"""

    sql_query: str = ""
    """生成的 SQL 查询（如有）。"""

    result: str = ""
    """结果或响应。"""
