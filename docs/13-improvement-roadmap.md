# 13 后端改进总览与目标架构

> 状态：设计提案。本文描述 QueryWeaver-NG 后端下一阶段的目标架构和实施顺序，不代表相关能力已经落地。代码、自动化测试和已发布 API 仍是当前行为的最终依据。

## 1. 背景与结论

QueryWeaver-NG 已经具备多数据库路由、Neo4j + Chroma 双存储、混合 Schema 检索、动态重探索、SQL 自动修复、破坏性操作确认、业务指标、长期记忆和查询历史。下一阶段不应重写这些领域能力，而应补齐四类工程底座：

1. **质量闭环**：用数据集和可比较报告度量 Text2SQL 的真实准确率。
2. **确定性治理**：在 LLM 与数据库之间增加 SQL AST 语义策略层。
3. **运行可解释性**：用统一请求上下文、Span、Metric 和 Audit 还原一次查询的全过程。
4. **架构可演进性**：把 `api/core/text2sql.py` 的过程式主流程拆成类型化阶段与稳定能力接口。

最高优先级不是重构，而是先建立评测和观测基线。没有基线时，Prompt、模型、检索和修复逻辑的任何调整都无法证明是提升还是回退。

## 2. 当前基线

> 相关代码：`api/core/text2sql.py:256-925`、`api/core/pipeline.py:71-421`、`api/graph.py:277-422`、`api/storage/stores.py:1-30`、`api/storage/storage_sync.py:203-321`。

### 2.1 应保留的能力

| 能力 | 当前实现 | 改进原则 |
|---|---|---|
| 多数据源 | 按 URL 选择 PostgreSQL、MySQL 或 Snowflake loader | 保持公共 SDK 和 URL 路由行为 |
| 租户隔离 | 私有 graph 使用 `user_id_graph_id`，公共演示图有独立规则 | 新状态、Trace、评测和记忆必须继承同一作用域 |
| Schema 存储 | Neo4j 为关系权威源，Chroma 为向量索引 | 不替换存储组合，只补接口、可靠性与观测 |
| 动态重探索 | 最多 N 轮、描述去重、无新增表退出、总表数预算 | 把隐式循环变量提升为可观测治理状态 |
| SQL 安全 | sqlglot fail-closed 分类、写操作确认、演示图只读 | 在其前后增加语义治理，不削弱现有安全边界 |
| SQL Healing | 执行失败后最多三次修复，自动修复不得执行破坏性 SQL | 增加受约束修复和最佳 SQL 锚点，保留现有 Healer |
| 记忆 | Graphiti 长期记忆 + Chroma 查询案例 | 增加人工验证等级，不替换后端 |
| 历史 | Neo4j 元数据 + 本地 CSV | 通过 ArtifactStore 抽象支持多实例部署 |

### 2.2 主要结构性缺口

- `run_query()` 同时承担上下文解析、模型调用、检索、重规划、SQL 治理、执行、修复、格式化和持久化，修改任一阶段都容易影响整个流程。
- 不同阶段通过普通字典交换信息，字段约束、错误分类和测试替身不够稳定。
- 现有日志能看到局部耗时，但缺少贯穿请求的 `request_id`、`conversation_id` 和父子 Span。
- 测试重点是代码契约和分支行为，尚无问题数据集、标准 SQL、结果等价和版本对比组成的 Text2SQL 质量门禁。
- SQL 能否执行与 SQL 是否符合用户语义尚未形成独立、确定性的判定层。
- 客户端提交短对话历史，服务端没有可恢复、可审计的完整 ConversationStore。

## 3. 目标架构

```text
HTTP / Python SDK
        │
        ▼
QueryExecutionContext
request_id / conversation_id / user_id / graph_id / dialect / model
        │
        ▼
PipelineOrchestrator
        │
        ├─ DatabaseContextStage
        ├─ RelevancyStage
        ├─ SchemaRetrievalStage
        ├─ MemoryContextStage
        ├─ AnalysisAndReplanStage
        ├─ SqlGovernanceStage
        ├─ SqlExecutionAndHealingStage
        └─ ResponseAndPersistenceStage
        │
        ▼
QueryResult + PipelineTrace + 流式兼容事件

横切能力：LifecycleHook / LlmMiddleware / Observability / Audit / RecoveryPolicy
离线能力：EvaluationRunner 复用相同的 Stage、Trace 与 SqlRunner
基础设施：Stores / SchemaExtractor / SchemaIndex / SqlRunner / ArtifactStore
```

### 3.1 架构原则

1. **线上与评测共用同一执行内核**：评测不得复制一套“简化版管线”。
2. **LLM 提议、策略层裁决**：模型生成 SQL，确定性代码负责安全、复杂度和可检查的语义约束。
3. **领域失败与基础设施失败分离**：问题不可翻译、Schema 不足、SQL 被策略拒绝、数据库超时和模型不可用必须是不同错误类别。
4. **横切能力不侵入阶段实现**：观测、审计、限流、缓存和恢复通过 provider、middleware 或 hook 注入。
5. **兼容优先**：现有 `/api/v1`、SDK `QueryResult` 和流事件在迁移期保持兼容；新增字段必须可选。
6. **最小权限仍是最终安全边界**：应用层 SQL 检查不能替代数据库只读账号、只读事务和数据库原生 RLS。

## 4. 工作流与依赖关系

| 阶段 | 主要交付物 | 依赖 | 退出条件 |
|---|---|---|---|
| P0-A 质量与 Trace 基线 | EvaluationDataset、PipelineTrace、基线报告 | 无 | 固定数据集可重复运行并输出版本化报告 |
| P0-B SQL 语义治理 | SqlInspection、PolicyGate、治理事件 | P0-A | 治理开启后准确率不下降，危险/复杂 SQL 拦截测试通过 |
| P0-C 可观测与审计 | QueryExecutionContext、Span、Metric、AuditEvent | P0-A | 单个 request_id 可还原全链路，无敏感信息泄漏 |
| P1-A 管线拆分 | PipelineStage、Orchestrator、StageResult | P0-A/P0-C | 新旧路径事件与 QueryResult 契约一致 |
| P1-B 能力接口拆分 | SchemaExtractor、SqlRunner、DialectAdapter 等 | P1-A | 三种数据库契约测试共用同一套测试集 |
| P1-C Schema 可靠性 | 治理状态、重试分类、恢复/续跑 | P1-A | 故障注入下无错误删除、可识别中断原因 |
| P2 平台增强 | ConversationStore、verified memory、ArtifactStore、可选 RLS | P1 | 多实例和长会话场景通过验收 |

## 5. 建议包结构

```text
api/
  core/
    context.py
    events.py
    orchestrator.py
    stages/
      database_context.py
      relevancy.py
      schema_retrieval.py
      memory_context.py
      analysis_replan.py
      sql_governance.py
      sql_execution.py
      response_persistence.py
  capabilities/
    schema_extractor.py
    schema_index.py
    sql_runner.py
    dialect.py
    artifact_store.py
    conversation_store.py
  governance/
    models.py
    inspector.py
    policy.py
    state.py
  observability/
    base.py
    logging_provider.py
    audit.py
  evaluation/
    models.py
    dataset.py
    runtime.py
    evaluators.py
    runner.py
    report.py
    cli.py
```

目录是目标责任边界，不要求一次性移动全部文件。第一阶段可以保留旧模块，通过 Facade 调用新组件。

## 6. 全局数据契约

### 6.1 QueryExecutionContext

```python
@dataclass(slots=True)
class QueryExecutionContext:
    request_id: str
    conversation_id: str | None
    user_id: str
    graph_id: str
    namespaced_graph_id: str
    database_type: str
    model_id: str | None
    started_at: datetime
    stores: Stores
    trace: PipelineTrace
    metadata: dict[str, Any] = field(default_factory=dict)
```

上下文不得保存明文 API Key、数据库密码、完整连接串或未经裁剪的结果集。

### 6.2 StageResult

```python
@dataclass(slots=True)
class StageResult(Generic[T]):
    value: T | None
    status: Literal["success", "skipped", "rejected", "failed"]
    error: PipelineError | None = None
    events: list[PipelineEvent] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
```

阶段失败必须通过稳定错误码表达；禁止依赖日志文本判断控制流。

## 7. 功能开关与兼容

建议新增以下开关，并在初期默认关闭改变行为的功能：

| 配置 | 初始默认值 | 作用 |
|---|---:|---|
| `PIPELINE_V2_ENABLED` | false | 按用户或 graph 灰度启用新编排器 |
| `PIPELINE_TRACE_ENABLED` | true | 生成结构化 Trace；可只输出日志 provider |
| `SQL_GOVERNANCE_ENABLED` | false | 启用 SQL 语义治理 |
| `SQL_GOVERNANCE_MODE` | observe | `observe` 只记录，`enforce` 才拒绝 |
| `EVALUATION_ARTIFACT_PATH` | `./evaluation_results` | 保存离线评测产物 |
| `CONVERSATION_STORE_ENABLED` | false | 服务端持久化完整会话 |
| `VERIFIED_MEMORY_ONLY` | false | 只召回人工验证案例 |
| `ARTIFACT_STORE_BACKEND` | local | `local` 或后续对象存储实现 |

回滚时关闭开关并回到旧 Orchestrator；数据结构变更必须向后兼容，不能要求删除已有 Neo4j/Chroma 数据。

## 8. 全局验收指标

| 维度 | 最低要求 |
|---|---|
| 正确率 | 固定核心数据集执行结果通过率不得低于基线 |
| 安全 | 现有破坏性 SQL、演示图只读、确认流程测试全部保持通过 |
| 性能 | P50 不明显回退；P95 增量需有阶段归因，默认建议不超过基线 10% |
| 稳定性 | 关键阶段错误率可按模型、数据库类型、graph 和错误码聚合 |
| 兼容 | 现有 SDK、SSE 事件消费者和历史接口无需同步升级即可继续工作 |
| 隐私 | Trace、日志和评测产物中不存在 API Key、密码、完整连接串和未授权结果 |
| 可测试 | 每个 Stage、Policy 和 Capability 都可使用内存替身独立测试 |

## 9. 明确不做的事项

- 不重写前端。
- 不替换 Neo4j、Chroma 或 Graphiti。
- 不把固定管线立即改造成由 LLM 自由选择工具的开放循环。
- 不复制基于正则拼接的 RLS 实现。
- 不用应用层治理替代数据库权限。
- 不在缺少基线评测时同时调整模型、Prompt、检索、治理和重构。

## 10. 详细设计索引

- [14 Text2SQL 评测与质量门禁](14-evaluation-quality-system.md)
- [15 SQL 语义治理与受约束修复](15-sql-semantic-governance.md)
- [16 可观测性、审计与隐私](16-observability-audit.md)
- [17 管线分层与能力接口重构](17-pipeline-adapter-refactor.md)
- [18 会话、Schema、记忆与结果存储演进](18-state-memory-storage.md)
- [19 分阶段交付、测试与回滚计划](19-delivery-plan.md)
