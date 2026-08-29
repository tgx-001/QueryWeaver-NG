# 17 管线分层与能力接口重构

> 状态：设计提案 + P1 基础已实现。`api/pipeline_v2` 已提供 contracts/events/hooks/orchestrator、八个真实业务 Stage，并以默认关闭的 Facade 灰度接入 `run_query`；完整线上迁移仍未完成。当前实施记录见 [21](21-p1-pipeline-capabilities-schema-reliability.md)。

## 1. 当前问题

> 相关代码：`api/core/text2sql.py:256-925`、`api/core/pipeline.py:1-555`、`api/loaders/base_loader.py:16-82`、`api/storage/stores.py:1-30`。

`run_query()` 和 `run_confirmed()` 直接协调多种职责：

- graph 命名和数据库上下文；
- 相关性模型；
- Schema、指标和记忆检索；
- AnalysisAgent 与重探索；
- SQL 标识符、安全和确认；
- 线程化执行、超时和 Healing；
- DDL 后刷新；
- AI 格式化、记忆和历史保存；
- SSE 事件与最终 `QueryResult`。

这导致局部修改需要构造大量依赖，阶段复用困难，错误和元数据通过非正式 dict 传递。`BaseLoader` 正式抽象的只有 `load()` 与 sample query，但调用方还依赖具体 loader 上的 `execute_sql_query()`、`is_schema_modifying_query()` 等方法，接口与实际能力不一致。

## 2. 目标与非目标

### 2.1 目标

- 每个阶段只有一个主要职责；
- 阶段输入输出有类型和稳定错误；
- 线上、SDK 和评测使用同一 Orchestrator；
- 横切能力通过 hook/middleware/provider 注入；
- 三种数据库通过统一 Capability 契约接受测试；
- 现有 SSE、`QueryResult.to_dict()` 和确认路径保持兼容；
- 可逐步迁移和按开关回滚。

### 2.2 非目标

- 不在第一阶段变成 LLM 自主工具循环；
- 不替换现有 Agent、Stores 或 loader 实现；
- 不一次性移动所有模块；
- 不改变公开 URL、认证方式或数据库连接格式；
- 不把基础设施异常都交给 HealerAgent。

## 3. 核心接口

```python
TInput = TypeVar("TInput")
TOutput = TypeVar("TOutput")


class PipelineStage(Protocol, Generic[TInput, TOutput]):
    name: str

    async def run(
        self,
        context: QueryExecutionContext,
        value: TInput,
    ) -> StageResult[TOutput]: ...


class LifecycleHook(Protocol):
    async def before_stage(
        self, context: QueryExecutionContext, stage: str, value: Any
    ) -> Any: ...

    async def after_stage(
        self, context: QueryExecutionContext, stage: str, result: StageResult[Any]
    ) -> StageResult[Any]: ...


class LlmMiddleware(Protocol):
    async def before_request(self, context, request): ...
    async def after_response(self, context, request, response): ...
    async def on_error(self, context, request, error): ...
```

Stage 可以发出领域事件，但不直接知道 HTTP StreamingResponse。

## 4. 状态模型

不要把全部状态放进一个无约束 dict。建议使用逐步扩展的不可变/受控数据类：

```python
@dataclass(slots=True)
class QueryInput:
    question: str
    chat_history: list[str]
    result_history: list[str]
    instructions: str | None
    use_user_rules: bool
    use_memory: bool


@dataclass(slots=True)
class DatabaseContext:
    query: QueryInput
    db_description: str
    db_url_ref: str
    database_type: str
    user_rules: str | None
    dialect: str


@dataclass(slots=True)
class RetrievedContext:
    database: DatabaseContext
    tables: list[TableContext]
    metric_context: str | None
    memory_context: str | None


@dataclass(slots=True)
class SqlCandidate:
    sql: str
    confidence: float
    explanation: str
    missing_information: str
    ambiguities: str
    replanning: ReplanningState
```

连接串不进入普通 `DatabaseContext`；通过连接引用或受保护的 SqlRunner 实例执行。

## 5. 阶段职责

### 5.1 DatabaseContextStage

- graph 名称解析与存在性检查；
- 会话输入校验和短历史截断；
- 数据库描述、URL/连接引用、用户规则；
- database_type、loader/capability 选择；
- 产生 `database_context_loaded` 事件。

### 5.2 RelevancyStage

- 仅负责相关性判断和必要追问；
- 模型超时使用稳定错误分类；
- 不初始化 Graphiti，不做 Schema 检索；
- 不相关结果用 `StageResult.rejected` 或领域结果表达，不抛内部异常。

### 5.3 SchemaRetrievalStage

- 并发执行 Schema 和可选指标检索；
- 输出标准 `TableContext`；
- 记录初始命中、向量/图扩展摘要和预算；
- 具体 Neo4j/Chroma 访问通过 SchemaIndex。

### 5.4 MemoryContextStage

- 可选、可超时、可降级；
- 输出查询案例和长期记忆的受限摘要；
- 不因记忆不可用而让主查询失败；
- 记录 verified/unverified 案例数量。

### 5.5 AnalysisAndReplanStage

- 调用 AnalysisAgent；
- 管理显式 ReplanningState；
- 只通过 SchemaIndex 做定向补充检索；
- 保持轮次、描述去重、无新增表退出和总表数预算；
- 输出一个最终 SqlCandidate 或追问结果。

### 5.6 SqlGovernanceStage

- 方言与标识符规范化；
- 调用 SqlInspector/PolicyGate；
- 执行 observe/enforce；
- 必要时调用 Governance Repair；
- 破坏性 SQL 返回确认需求，不直接执行。

### 5.7 SqlExecutionAndHealingStage

- SqlRunner 线程/异步隔离、超时与行限制；
- 数据库错误分类；
- 仅对可修复的 SQL 错误调用 Healer；
- healed SQL 必须回到治理阶段；
- 标记 DDL/schema 修改。

### 5.8 ResponseAndPersistenceStage

- 结果格式化；
- 生成最终 QueryResult；
- DDL 成功后触发 SchemaRefresher；
- 记忆与历史保存作为受观测后台任务；
- 持久化失败不篡改已成功的 SQL 执行状态，但写入警告。

## 6. Orchestrator

```python
class PipelineOrchestrator:
    def __init__(
        self,
        stages: PipelineStages,
        hooks: Sequence[LifecycleHook] = (),
        event_sink: PipelineEventSink | None = None,
    ) -> None: ...

    async def run(
        self,
        context: QueryExecutionContext,
        request: QueryRequest,
    ) -> QueryResult: ...
```

Orchestrator 负责阶段顺序、短路、Hook、Span 和错误到公共结果的映射；领域计算留在 Stage 内。

## 7. 事件适配与兼容

### 7.1 内部事件

```python
class PipelineEvent(BaseModel):
    type: str
    stage: str
    request_id: str
    sequence: int
    occurred_at: datetime
    final_response: bool = False
    payload: dict[str, Any] = {}
```

### 7.2 旧事件适配器

`LegacyStreamEventAdapter` 将内部事件转换为现有：

- `reasoning_step`；
- `followup_questions`；
- `schema_reexploration`；
- `sql_query`；
- `destructive_confirmation`；
- `healing_success/failed`；
- `query_result`、`result_truncated`；
- `ai_response`、`error`。

事件 message 只用于展示，消费者不得再解析 message 判断阶段。新增稳定 `stage`、`sequence` 和 `error_code` 字段均为可选。

### 7.3 QueryResult

保留 `api/core/result_models.py` 的平铺兼容属性。新 metadata 可先加入可选嵌套字段：

```python
trace_id: str | None = None
governance: QueryGovernanceMetadata | None = None
stage_timings: dict[str, float] = field(default_factory=dict)
warnings: list[str] = field(default_factory=list)
```

## 8. Capability 拆分

### 8.1 SchemaExtractor

```python
class SchemaExtractor(Protocol):
    async def list_tables(self) -> list[str]: ...
    async def extract_table(self, name: str) -> TableSchema | None: ...
    async def extract_all(self) -> ExtractedSchema: ...
```

三种 loader 先通过 Adapter 实现该接口，原方法保留到迁移完成。

### 8.2 SqlRunner

```python
class SqlRunner(Protocol):
    dialect: str
    async def execute(
        self, sql: str, *, timeout_seconds: float, max_rows: int
    ) -> QueryRows: ...
```

由实现内部决定 `asyncio.to_thread`、驱动取消和只读事务。Orchestrator 不再调用 loader class static method。

### 8.3 DialectAdapter

负责：sqlglot dialect、标识符引号、Schema 修改识别、方言函数规范化和只读事务能力。避免把方言 if/else 分散在 Agent、Pipeline 和 Loader 中。

### 8.4 SchemaIndex

封装 Neo4j + Chroma 的 Schema 写入、混合搜索、关系扩展和删除。现有 `Stores` 保留为底层注入句柄。

### 8.5 SchemaRefresher

封装 prepare/commit、刷新进度、失败分类和恢复。DDL 后刷新与管理 API 刷新使用同一接口。

### 8.6 ArtifactStore

封装查询结果文件的保存、读取、删除和签名下载；本地实现保持现有路径行为。

## 9. 依赖注入

在 `app_factory` 或 extensions 层组装依赖：

```python
@dataclass(frozen=True)
class QueryServices:
    stores: Stores
    schema_index: SchemaIndex
    runner_factory: SqlRunnerFactory
    dialect_registry: DialectRegistry
    artifact_store: ArtifactStore
    conversation_store: ConversationStore | None
    observability: ObservabilityProvider
    audit: AuditLogger
```

路由只解析认证和请求模型，然后调用 Facade。测试可以直接传入 FakeServices。

## 10. 恢复策略

统一 `RecoveryDecision`：

```python
class RecoveryDecision(BaseModel):
    action: Literal["retry", "repair", "degrade", "followup", "fail"]
    delay_ms: int = 0
    max_attempts: int = 0
    reason_code: str
```

- 模型/embedding 临时错误可指数退避；
- 记忆不可用可 degrade；
- Schema 不足可定向重探索；
- SQL 策略问题走 repair；
- SQL 语法/列名错误走 Healer；
- 权限、连接和资源错误应 fail，不让 LLM 猜测。

## 11. 迁移顺序

1. 提取纯数据模型和 EventSink，不改流程。
2. 用 Facade 包装旧 `run_query()`，建立 Context 和 Trace。
3. 依次提取 DatabaseContext、Relevancy、SchemaRetrieval、AnalysisAndReplan。
4. 接入独立 SqlGovernanceStage。
5. 提取 SqlExecution、Response/Persistence。
6. 引入 Capability Adapter，让旧 loader 实现新接口。
7. 在评测和受控用户上启用 `PIPELINE_V2_ENABLED`。
8. 新旧路径输出等价后切换默认值，最后删除旧编排代码。

一次 PR 最多迁移一个阶段或一个横切接口，避免无法定位回归。

## 12. 测试与完成定义

- 每个 Stage 有成功、跳过、拒绝、失败和超时测试；
- Stage 测试不需要启动 FastAPI、Neo4j、Chroma 或真实模型；
- 三种 SqlRunner 通过相同契约测试；
- 新旧 Pipeline 对固定假模型产生相同事件顺序和 QueryResult；
- 写操作确认、演示图只读、Healing、DDL 刷新和结果截断全部兼容；
- Hook/Provider 失败按配置隔离，不破坏主流程；
- 评测 Runner 使用 Pipeline V2 而非专用实现；
- `PIPELINE_V2_ENABLED=false` 可即时回滚。
