# P1 Pipeline V2、Capability 与 Schema Reliability 实施说明

> 状态：已实现（P1 的基础契约、能力层、Schema Job 可靠性内核，以及 `run_query` 的可选灰度 Facade）。
> 本文是当前代码的实施记录，不表示所有 docs/13～19 工作包都已经上线。

## 1. 本轮落地范围

当前实现把 Text2SQL 主路径拆成可独立测试的八个业务 Stage，并通过一个默认关闭的 Facade 接入 `run_query`。旧 `run_confirmed` 仍保持 legacy 路径。默认配置为 `PIPELINE_V2_ENABLED=false`，因此未显式打开开关时不创建 V2 capability、不创建 V2 queue，也不改变旧 SSE 事件流。

```mermaid
flowchart LR
    A[run_query] --> B{PIPELINE_V2_ENABLED?}
    B -- false --> L[Legacy generator]
    B -- true --> F[PipelineV2Facade]
    F --> Q[QueueDeliveryEventSink]
    F --> O[PipelineOrchestrator]
    O --> S1[1 DatabaseContext]
    S1 --> S2[2 Relevancy]
    S2 --> S3[3 SchemaMetricRetrieval]
    S3 --> S4[4 MemoryContext]
    S4 --> S5[5 AnalysisAndReplan]
    S5 --> S6[6 SqlGovernance]
    S6 --> S7[7 ExecutionAndHealing]
    S7 --> S8[8 ResponseAndPersistence]
    S8 --> R[_Final QueryResult]
    Q --> C[Legacy-shaped delivery dictionaries]
```

八个 Stage 都是实际类实例；没有把整个 legacy generator 包装成一个“Legacy Stage”。Stage 之间传递不可变 `PipelineState`，运行时 capability、memory tool 等句柄只存在于 request-local runtime 字段，并由 Orchestrator 的 finally 路径释放。

## 2. 两条数据通道与隐私边界

内部管线事件和对客户端授权的交付事件严格分离：

```mermaid
flowchart TB
    S[Stage] --> T[PipelineEvent + QueryExecutionContext.trace]
    T --> I[内部观测/Provider\n有界、脱敏、SQL 只保留 signature]
    S --> D[DeliveryEvent]
    D --> A[显式授权的 Queue sink]
    A --> E[to_legacy_dict]
    E --> U[客户端 SSE\n可包含授权 SQL/结果]
```

- `api/observability/` 的 `QueryExecutionContext`、`PipelineTrace`、`StageTrace` 记录 request、graph、dialect、模型标签、阶段耗时和 warning；不会保存 API key、密码、完整 DB URL 或完整结果。
- `api/pipeline_v2/events.py` 的 `PipelineEvent` 统一深冻结 payload，并集中对 URL、secret、SQL、result 做有界脱敏。`PipelineOrchestrator` 返回的 internal events 只包含阶段开始/结束摘要。
- `api/pipeline_v2/delivery.py` 的 `DeliveryEvent` 是独立授权通道。它的 `repr` 不展示 payload，只有 `to_legacy_dict()` 才把授权 payload 物化到旧 SSE/`QueryResult` 边界；内部 `PipelineState`、trace、PipelineOutput 的 `to_dict()` 仍不含 SQL 原文和行数据。
- `PipelineOutput.authorized_dict()` 是最终 SQL/rows 的明确交付边界。客户端断开时 Facade 会取消 producer、关闭 queue，并让 Orchestrator finally 清理 capability。

## 3. Capability 与 opaque connection ref

```mermaid
sequenceDiagram
    participant DB as DatabaseContextStage
    participant F as LoaderCapabilityFactory
    participant R as OpaqueConnectionRegistry
    participant X as SqlRunner
    participant C as Cleanup/finally
    DB->>F: resolve graph + read db description
    F->>R: register(db_url)
    R-->>F: opaque connection_ref
    F-->>DB: DialectAdapter + LoaderSqlRunner
    DB->>X: execute(read-only SQL)
    X->>R: resolve(ref) only at execution boundary
    C->>R: release/remove(ref), exactly once
```

相关实现位于：

- `api/capabilities/dialect.py`：PostgreSQL、MySQL、Snowflake 的统一方言注册、单语句解析、破坏性分类和标识符引用适配；复用现有安全检测，不复制另一套 SQL 算法。
- `api/capabilities/connections.py`：线程安全的 request/process scoped opaque registry；`repr`、`to_dict`、ref 本身都不泄露 URL 或密码。
- `api/capabilities/sql_runner.py`：默认只读、fail-closed 的 `LoaderSqlRunner`，统一 QueryRows 和稳定错误。线程驱动超时只能停止等待，不能取消底层驱动，因此 capability metadata 明确 `cooperative_cancellation=false`。
- `api/capabilities/factory.py`：复用 `get_database_type_and_loader` 与 registry 组装方言/runner/bundle；未知 scheme 或构建失败不会遗留 ref。
- `api/capabilities/schema.py`、`schema_index.py`、`schema_refresher.py`：安全 schema 提取、graph-scoped index 和注入式刷新适配。结构 hash 排除 description/sample values 等非结构内容。

## 4. Schema Job 状态、重试与续跑

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> extracting
    extracting --> preparing
    extracting --> failed
    preparing --> committing
    preparing --> extracting: transient retry
    preparing --> failed
    committing --> completed: commit + consistency check
    committing --> failed: partial_commit/resumable
    failed --> extracting: resume + source_hash match
    failed --> failed: transient retry budget exhausted
    failed --> [*]: source_hash_changed/permanent
    completed --> [*]
```

`api/schema_jobs/` 提供不可变 `SchemaSyncJob`、线程/协程安全的 `InMemorySchemaSyncJobStore`、稳定失败分类和 `SchemaSyncCoordinator`。只有 `transient` 错误自动重试；提交阶段失败标记 `partial_commit` 与 `resumable`，续跑会重新提取并严格比较 `source_hash`，不一致时 fail-closed，绝不直接提交旧 prepared payload。

`storage_adapter.py` 接入现有 `storage_sync` 的 prepare/commit/replace 边界并记录 phase。双写（Neo4j + Chroma）不是原子事务，但 phase、提交后 consistency check 和可续跑状态让部分提交可检测。prepared payload 默认只在进程内存中保存，进程重启后不能恢复，当前实现没有虚构跨进程持久化。

## 5. Facade、配置与回滚

`api/pipeline_v2/defaults.py` 负责默认八阶段装配；`api/pipeline_v2/facade.py` 负责请求输入规范化、`validate_custom_model`、queue producer/consumer、取消清理和 `PipelineOutput -> QueryResult/_Final` 映射。当前只在 `api/core/text2sql.py::_run_query` 的最前面按开关分流，`run_confirmed` 仍 legacy。

配置边界：

- `PIPELINE_V2_ENABLED` 采用严格 bool 解析，默认 `false`；`.env.example` 标注为 bootstrap-only traffic switch。
- false 路径不双跑、不创建 opaque ref、不注册 V2 delivery sink，保留旧事件和公开返回结构。
- 灰度建议按环境/用户/graph 逐步打开，观察 request_id、stage timings、warnings 和稳定 error code；出现问题时把开关恢复为 `false` 即回滚到 legacy。已创建的 request 会在自身 finally 中清理 capability，不依赖新请求开关。

## 6. 验证证据

无外部模型、数据库或真实凭据的 golden contract 位于 `tests/integration/test_pipeline_v2_golden_contract.py`。它对七个语义场景运行真实默认八阶段：普通 SELECT（非空、截断）、off-topic、analysis replan/follow-up、governance enforce reject、demo destructive block、destructive confirmation、初始执行失败后 heal success。legacy 侧使用固定 fixture，因为 CI 不提供真实 graph/model/DB；测试只忽略 V2 新增的 `stage/request_id/sequence/occurred_at` envelope，并比较事件类型、最终响应、SQL/confirmation/error code 与 QueryResult 平铺字段。

同时包含内部 `PipelineEvent`、trace、state 的敏感扫描；SQL/URL/API key 不得出现在内部序列化。授权 `DeliveryEvent` 的 SQL/结果只在显式 delivery 测试边界出现。

本轮在当前环境的验证结果：

- `python -m pytest -q tests/integration/test_pipeline_v2_golden_contract.py`：9 passed。
- A4 相关 Facade/现有 Pipeline V2 单测：94 passed（此前复核结果）。
- 当前全量 `python -m pytest -q`：364 passed, 1 warning；文档不把无外部 fixture 的 golden 结果描述为真实业务基线。

## 7. 与 docs/17～19 的对应关系

- docs/17 的 Pipeline adapter 目标：P1 基础 contracts、events、hooks、orchestrator、八 Stage 和 `run_query` 灰度 Facade 已实现；完整 Pipeline V2 迁移、所有 legacy edge case 和生产观测接管仍需后续工作。
- docs/18 的 state/memory/storage 目标：不可变 request state、memory stage、capability 层、Schema Job 状态/重试/续跑和 storage adapter 已实现；服务端会话、Artifact、长期记忆治理和跨进程 prepared store 尚未完成。
- docs/19 的交付计划：WP1 的 Trace/Governance/Evaluation foundation 与 P1 的 pipeline/capability/schema reliability 工作包已落地部分基础；其余 WP、CI 门禁、全量线上切换仍是计划。

## 8. 明确未实现与风险

以下内容不能从本轮代码推断为已上线：

- 没有真实 fixture/profile resolver、生产 baseline 指标、CI regression gate 或 LLM judge。
- 没有 Audit 强一致存储、完整 OTel exporter、Pipeline V2 全量拆分迁移、RLS/字符串改写和新的 RepairAgent。
- `run_confirmed` 仍是 legacy；本轮灰度只覆盖 `run_query`。
- Schema Job adapter 尚未替换三个 loader 的在线 load/refresh 入口；需要单独的切流和生产验证。
- storage 双写非原子；prepared payload 不能跨进程恢复；线程数据库 timeout 不能硬取消底层驱动。
- WP5 及之后的服务端会话、memory/artifact 长期存储、审计和运维门禁仍未完成。

因此本实现是默认关闭、可回滚的工程基础，不应表述为已经完成生产上线。
