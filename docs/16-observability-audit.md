# 16 可观测性、审计与隐私

> 状态：设计提案。目标是让一次 Text2SQL 请求可以按 request_id 完整还原，同时确保 Trace、日志和评测产物不泄露密钥或业务数据。

## 1. 当前状态

> 相关代码：`api/core/text2sql.py:256-925`、`api/routes/usage_tracking.py:90-143`、`api/history/service.py:57-102`、`api/model_errors.py:1-90`。

当前实现已经记录部分阶段耗时、模型错误和查询用量，并把成功查询的元数据与 CSV 保存到历史记录。但信息分散在普通日志、SSE 事件、Neo4j 历史和后台任务中，存在以下缺口：

- 没有贯穿 HTTP、模型、检索、数据库执行和后台持久化的统一 `request_id`；
- 无法直接计算每个阶段的 P50/P95、错误率、重探索收益和 Healing 成本；
- 日志文本既承担运维信息又被迫承载部分控制上下文，字段不稳定；
- 破坏性确认、策略拒绝和 SQL 执行缺少统一审计事件；
- 模型 Token、请求数、缓存/记忆命中和供应商错误缺少统一指标；
- 没有集中定义哪些字段允许进入日志、Trace、Audit 或历史。

## 2. 三类记录必须分离

| 类型 | 目的 | 典型保留期 | 是否允许存业务结果 |
|---|---|---:|---|
| Observability | 性能、错误率、容量、调试 | 短到中期 | 默认不允许，仅摘要 |
| Audit | 谁在何时对什么资源做了什么 | 中到长期 | 只保存必要证据和哈希 |
| Query History | 用户主动查看和下载历史查询结果 | 由产品策略决定 | 可保存，但必须用户隔离和受控访问 |

三者不能复用同一份“万能日志”。删除历史结果不应破坏审计；关闭可观测采样也不应关闭安全审计。

## 3. 请求上下文

```python
@dataclass(slots=True)
class QueryExecutionContext:
    request_id: str
    trace_id: str
    conversation_id: str | None
    user_id: str
    graph_id: str
    namespaced_graph_id: str
    database_type: str | None
    model_id: str | None
    entrypoint: Literal["http", "sdk", "evaluation"]
    started_at: datetime
    observability: ObservabilityProvider
    audit: AuditLogger
    metadata: dict[str, Any] = field(default_factory=dict)
```

### 3.1 生成与传播

- HTTP 中间件优先接受合法的外部 `X-Request-ID`，否则生成 UUID；始终生成内部 trace_id。
- SDK 请求可选携带 request_id/conversation_id；未提供时由客户端或服务端生成。
- 所有 Stage、模型调用、Stores、SqlRunner、后台记忆和历史任务显式接收 Context 或其不可变子集。
- 流事件增加可选 `request_id`，但不能把 user_id、连接串或内部 graph 命名直接暴露给无权限客户端。
- 后台任务必须复制需要的上下文字段，不能依赖请求结束后失效的 ContextVar。

## 4. Provider 接口

```python
class ObservabilityProvider(Protocol):
    async def start_span(
        self,
        name: str,
        *,
        parent: Span | None = None,
        attributes: Mapping[str, Scalar] | None = None,
    ) -> Span: ...

    async def end_span(
        self,
        span: Span,
        *,
        status: Literal["ok", "error"],
        attributes: Mapping[str, Scalar] | None = None,
    ) -> None: ...

    async def record_metric(
        self,
        name: str,
        value: float,
        *,
        unit: str = "",
        tags: Mapping[str, str] | None = None,
    ) -> None: ...
```

第一版提供 `LoggingObservabilityProvider` 和 `NoOpObservabilityProvider`；接口稳定后再接 OpenTelemetry/Prometheus。Stage 不能直接依赖具体监控 SDK。

## 5. Span 规范

根 Span：`queryweaver.query`。

| Span | 关键属性 |
|---|---|
| `query.database_context` | database_type、graph_ref、cache_hit |
| `query.relevancy` | model、timeout、decision、error_code |
| `query.schema_retrieval` | initial_table_count、vector_top_k、duration |
| `query.metric_retrieval` | enabled、match_count |
| `query.memory_search` | enabled、available、match_count、degraded |
| `query.analysis` | model、translatable、confidence、token 摘要 |
| `query.schema_reexploration` | round、description_count、new_table_count、budget_truncated |
| `query.sql_governance` | mode、decision、violation_count、rule_version |
| `query.sql_execution` | database_type、duration、row_count、truncated、error_code |
| `query.sql_healing` | attempt_count、success、error_category、signature_changed |
| `query.response_formatting` | model、input_row_count、duration |
| `query.persistence.memory` | success、degraded |
| `query.persistence.history` | success、row_count、artifact_backend |

禁止作为高基数 Metric tag 的字段：request_id、conversation_id、用户邮箱、原始问题、SQL 文本、完整 graph_id。它们可以在受控 Trace 中保存哈希或有限引用。

## 6. 指标规范

### 6.1 请求指标

- `queryweaver.query.count{status,database_type,entrypoint}`
- `queryweaver.query.duration_ms{status,database_type}`
- `queryweaver.query.error.count{stage,error_code}`
- `queryweaver.query.result_rows{database_type,truncated}`

### 6.2 模型指标

- `queryweaver.llm.request.count{stage,model,status}`
- `queryweaver.llm.duration_ms{stage,model,status}`
- `queryweaver.llm.tokens{stage,model,direction}`
- `queryweaver.llm.timeout.count{stage,model}`
- `queryweaver.llm.parse_failure.count{stage,model}`

模型名需规范化并控制基数；自定义模型可映射为稳定 ID 或 provider family。

### 6.3 检索与治理指标

- `queryweaver.schema.initial_tables`
- `queryweaver.schema.reexploration.count{outcome}`
- `queryweaver.schema.reexploration.new_tables`
- `queryweaver.sql.governance.decision{mode,decision}`
- `queryweaver.sql.governance.violation{rule_id,severity}`
- `queryweaver.sql.healing.count{outcome,error_category}`
- `queryweaver.memory.search.count{outcome}`

## 7. Audit 模型

```python
class AuditEvent(BaseModel):
    event_id: str
    occurred_at: datetime
    request_id: str
    actor_id: str
    actor_type: Literal["user", "system", "evaluation"]
    action: str
    resource_type: str
    resource_id: str
    outcome: Literal["allowed", "denied", "confirmed", "cancelled", "failed"]
    reason_code: str | None = None
    policy_version: str | None = None
    evidence: dict[str, Scalar] = {}
```

### 7.1 必须审计的操作

- 私有 graph 的创建、刷新和删除；
- 用户规则与业务指标的新增、修改、发布和删除；
- 破坏性 SQL 被提出、确认、取消、执行成功或失败；
- SQL Policy 拒绝；
- Token 创建、撤销和认证失败阈值事件；
- 历史 CSV 下载和结果 Artifact 删除；
- 管理员执行的评测数据集或 RLS 策略变更。

### 7.2 SQL 证据

默认保存：SQL SHA-256、语句类型、涉及表、策略决策、确认时间、执行状态。完整 SQL 只有在部署方明确允许、加密存储且访问受控时才保存。

## 8. 隐私与脱敏

### 8.1 永不记录

- LLM/Embedding API Key；
- 数据库密码、完整连接串和 OAuth Secret；
- Cookie、Bearer Token、CSRF Token；
- 原始 `.env`；
- 无授权的完整查询结果；
- 模型请求中的系统 Prompt 全文。

### 8.2 默认摘要

| 原始数据 | 默认记录 |
|---|---|
| 用户问题 | 长度、语言、SHA-256，可选受控采样 |
| SQL | 哈希、字符数、语句类型、表集合、AST 特征 |
| Schema | 表数、列数、表名可选哈希 |
| 查询结果 | 行数、列数、列名可配置、截断状态 |
| graph_id | 不可逆 graph_ref；调试存储可受控保存内部 ID |
| 模型错误 | 稳定错误码、HTTP 状态、供应商类别，不保存响应中的密钥片段 |

建立集中 `RedactionPolicy`，日志、Trace、Audit 和评测报告不得各自实现不同脱敏规则。

## 9. 错误分类

```text
MODEL_TIMEOUT / MODEL_UNAVAILABLE / MODEL_INVALID_RESPONSE
EMBEDDING_TIMEOUT / EMBEDDING_UNAVAILABLE
SCHEMA_NOT_FOUND / SCHEMA_RETRIEVAL_FAILED / SCHEMA_BUDGET_EXHAUSTED
SQL_POLICY_REJECTED / SQL_PARSE_FAILED
SQL_TIMEOUT / SQL_PERMISSION_DENIED / SQL_EXECUTION_FAILED
HISTORY_PERSIST_FAILED / MEMORY_DEGRADED
INVALID_ARGUMENT / AUTH_DENIED / INTERNAL_ERROR
```

错误对象至少包含 `code`、`stage`、`retryable`、`public_message` 和内部 cause。API 只返回公开信息；Trace 保存类型和摘要。

## 10. 采样与保留

- 错误、策略拒绝和破坏性确认 Trace 100% 保留；
- 成功请求按配置采样；
- Metric 不采样，但必须控制标签基数；
- Audit 不随普通 Trace 采样关闭；
- 查询历史由用户/产品保留策略管理；
- 评测产物有独立目录、访问权限和清理策略。

保留期通过部署配置定义，并提供删除与导出路径；文档不得硬编码法律合规结论。

## 11. 实施步骤

1. 定义 Context、Span、Metric、AuditEvent 和 RedactionPolicy。
2. 在现有 `run_query()` 外层创建根 Span，并为当前阶段日志增加 request_id。
3. 将现有耗时日志迁移为子 Span，同时保留日志兼容。
4. 给模型调用、Stores、SqlRunner 和后台任务传递 Context。
5. 增加 Logging provider 和内存测试 provider。
6. 接入破坏性确认与策略拒绝 Audit。
7. 建立仪表盘和告警，再考虑 OpenTelemetry exporter。

## 12. 测试与验收

- 并发请求的 request_id/trace_id 不串联；
- 后台任务仍携带正确上下文；
- Provider 故障不得让查询主流程失败，Audit 强一致要求除外；
- 所有 Span 正常结束，异常路径带稳定 status/error_code；
- 高基数字段不会作为 Metric tag；
- 日志与 Trace 的密钥扫描测试通过；
- 破坏性确认的 Audit 事件顺序完整；
- 单个 request_id 能关联 API、模型、检索、SQL、Healing、历史和记忆；
- 默认配置不把完整问题、SQL 或结果写入通用日志。
