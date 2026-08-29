# 24 低延迟架构、模型角色、分阶段重试与评测优化

> 状态：已接受的改进方案，待分阶段实施。目标是在不牺牲 Text2SQL 执行准确率、安全边界和可观测性的前提下，降低首条 SQL 与端到端响应延迟，并使 Benchmark 的时间指标可解释、可比较。

## 1. 当前基线与根因

Pipeline V2 当前按八个阶段串行运行：

```text
database_context
  → relevancy
  → schema_retrieval（schema 与 metric 内部并行）
  → memory
  → analysis_and_replan
  → governance
  → execution_and_healing
  → response_and_persistence
```

当前实现已经做到：

- Schema 与 Metric 检索在同一 Stage 内并行；
- Memory 失败会降级为空上下文；
- Relevancy 在内部重试耗尽后 fail-open；
- 模型 SDK 内置重试关闭，由应用层执行 1、2、4 秒指数退避；
- Pipeline Stage 有独立 timeout，SQL 执行有行数和时间上限；
- EvaluationRunner 支持有界并发和每题隔离。

仍存在以下延迟问题：

1. Relevancy 完成后才开始 Schema 检索，两者没有数据依赖却串行相加；
2. Memory 在 Schema 后串行，启用时继续增加关键路径；
3. 通用模型重试为初始调用加最多三次重试；60 秒请求超时的理论预算可达到 `4×60+1+2+4=247` 秒；
4. Stage timeout 会被扩展到容纳完整通用重试预算，不能形成真正的端到端截止时间；
5. Relevancy、Analysis、Healer 和 Response Formatter 默认沿用同一个请求模型，轻任务没有独立小模型路由；
6. BIRD 即使只关心 SQL 执行等价，也会运行 Relevancy、Response Formatter 和持久化路径；
7. 评测报告主要保存每题 Runner 总耗时，旧事件适配 Trace 的阶段 `duration_ms` 可能为 0，难以准确归因。

HY3 50 题基线：

| 指标 | 当前值 |
|---|---:|
| 平均每题 | 88.01 秒 |
| P50 | 79.97 秒 |
| P95 | 154.20 秒 |
| 最快 | 39.78 秒 |
| 最慢 | 211.52 秒 |

单题时间远高于本地 SQL 执行时间，主耗时来自串行模型调用、Schema/embedding 以及超时重试。该判断应通过新增的原生 Stage timing 再验证，不能长期依赖事件时间戳推算。

## 2. 优化目标与原则

1. 将没有依赖关系的上下文任务并发执行，关键路径由求和变为取最大值。
2. 简单题走单次 Analysis 的快路径；重检索、Repair 和 Healer 只按条件触发。
3. 小模型承担分类和表达任务，强模型承担 SQL 推理与修复。
4. 重试次数、退避和降级策略由阶段决定，不再全局统一 1+3。
5. 每个请求有总 deadline；阶段重试必须服从剩余预算。
6. Benchmark 同时提供 SQL-only 与 end-to-end 两种明确模式，禁止混淆报告。
7. 延迟优化必须用相同用例、模型、数据库快照和并发做 paired comparison。

## 3. 推荐的低延迟架构

```mermaid
flowchart LR
    D[Database Context] --> F[Context Fan-out]
    F --> R[Relevancy: fast model]
    F --> S[Schema retrieval]
    F --> M[Metric retrieval]
    F --> Y[Memory lookup]
    R --> J[Context Join]
    S --> J
    M --> J
    Y --> J
    J --> A[Analysis: strong model]
    A --> V[Semantic + Governance]
    V --> E[SQL Execution]
    E -->|执行错误| H[Healer: repair model]
    H --> V
    E --> O[SQL Result Ready]
    O --> P[Response formatting: fast/template]
    O --> B[Async persistence]
```

### 3.1 Context Fan-out Stage

新增 `ContextFanoutStage`，在 DatabaseContext 完成后同时启动：

- Relevancy；
- Schema 检索；
- 可选 Metric 检索；
- 可选 Memory 检索。

Join 规则：

1. Schema 是 Analysis 的必需输入，失败时按现有错误契约终止；
2. Metric 和 Memory 是可选输入，超时或失败时记录 degraded 并使用空值；
3. Relevancy 明确返回 off-topic/inappropriate 时，取消尚未完成的检索任务并返回终态；
4. Relevancy 超时、Provider 错误或格式错误时 fail-open，不阻塞 Schema；
5. 取消必须向底层异步 HTTP/embedding 调用传播，不能留下后台孤儿任务；
6. 每个子任务有独立 Trace span、timeout 和 outcome；Fan-out Stage 记录整体 wall time。

并发后的理论关键路径：

```text
当前：T_relevancy + max(T_schema, T_metric) + T_memory
目标：max(T_relevancy, T_schema, T_metric, T_memory)
```

对 BIRD 全部 on-topic 的场景，提前检索几乎不会产生无效开销；生产流量中需监控 off-topic 比例和被取消任务成本。

### 3.2 快路径与自适应慢路径

快路径：

```text
context fan-out → 1 次 Analysis → 本地语义/Governance → SQL → 轻量响应
```

只有以下条件进入慢路径：

- Schema 召回缺失且 Analysis 提供明确表列描述；
- Semantic Checker 返回可修复 error；
- SQL 执行产生可由 SQL 修改解决的语法、表列或类型错误；
- 问题确实存在需要用户补充的信息；
- hard/复杂特征命中且配置允许第二候选。

禁止因为低置信度本身无限重试。每个请求需维护统一尝试预算：

```python
class AttemptBudget(BaseModel):
    model_calls_total: int
    analysis_calls: int
    semantic_repairs: int
    schema_replans: int
    healing_attempts: int
    deadline_remaining_ms: float
```

### 3.3 响应与持久化

生产模式：

- SQL 和有限结果可先产生 `query_result` 事件；
- Response Formatter 使用 fast model，失败时退化为确定性模板；
- 记忆和历史持久化在不影响所有权、安全和可靠性的前提下异步执行；
- 必须持久化的审计事件不能 fire-and-forget，应进入独立可靠队列或在请求结束前完成最小写入。

Benchmark SQL-only 模式：

- SQL 执行完成即结束被测管线；
- 不调用 Response Formatter；
- 不写查询历史或长期记忆；
- 仍运行语义检查、Governance 和只读 SQL 执行；
- 报告明确标记 `evaluation_mode=sql_only`。

## 4. 模型角色配置

`.env.example` 当前的 `LLM_SMALL_MODEL` 只用于 Graphiti 小模型，并未路由 Relevancy 或 Response Formatter。建议保留兼容，同时建立显式角色：

```dotenv
# 兼容默认模型
LLM_MODEL=
LLM_SMALL_MODEL=

# 新增角色模型；为空时按下述 fallback 链解析
LLM_SQL_MODEL=
LLM_FAST_MODEL=
LLM_REPAIR_MODEL=
EVALUATION_JUDGE_MODEL=
```

解析规则：

| 角色 | 使用阶段 | Fallback |
|---|---|---|
| `sql` | Analysis、Replan 的 SQL 生成 | `LLM_SQL_MODEL → LLM_MODEL` |
| `fast` | Relevancy、Follow-up、Response Formatter | `LLM_FAST_MODEL → LLM_SMALL_MODEL → LLM_MODEL` |
| `repair` | Semantic Repair、Healer | `LLM_REPAIR_MODEL → LLM_SQL_MODEL → LLM_MODEL` |
| `judge` | 仅离线 LLM Judge | 未配置则关闭，不回退到在线模型 |
| `embedding` | Schema/Metric/Memory 向量 | 保持独立 `EMBEDDING_MODEL` |

### 4.1 角色策略

- Relevancy：低温度、关闭思考、短 JSON，优先 fast；
- Analysis：低温度、结构化 Intent + SQL，使用 sql；
- Repair/Healer：需要理解 SQL 差异，默认使用 repair；
- Follow-up：只组织缺失信息，使用 fast；
- Response Formatter：fast 或确定性模板；
- Judge：只在离线评测运行，不能参与线上 SQL 选择。

用户请求中的 `custom_model` 应继续表示“该请求的主 SQL 模型”。是否同时覆盖 fast/repair 需要显式参数，不能无意中把一个慢模型应用到所有角色。建议新增：

```python
class RequestModelOverrides(BaseModel):
    sql_model: str | None = None
    fast_model: str | None = None
    repair_model: str | None = None
```

密钥仍只保存在 request-scoped closure/Context 中，不进入 State、Trace 或报告。

## 5. 分阶段重试策略

### 5.1 基本原则

- 仅重试瞬态错误：timeout、408、409、425、429、5xx 和显式 `retryable=true`；
- 鉴权、额度、参数、模型不存在、Schema 校验确定性失败不重试；
- 尊重 Provider `Retry-After`，否则使用指数退避加随机抖动；
- SDK 内置重试保持关闭，避免与应用层相乘；
- 格式修复、传输重试、语义修复和数据库 Healing 使用独立计数；
- 每次重试前检查请求剩余 deadline，不足以完成下一次调用时立即降级或失败；
- Trace 记录 role、attempt、error class、backoff、剩余预算，但不记录原始敏感错误正文。

### 5.2 推荐初始策略

| 阶段 | 初始调用 + 重试 | 退避建议 | 预算耗尽后的行为 |
|---|---:|---|---|
| Relevancy | 1 + 1 | 0.5s + jitter | fail-open，按 on-topic 继续 |
| Schema embedding/检索 | 1 + 1 | 0.25～0.75s | 使用缓存/词法召回；仍无 Schema 则失败 |
| Metric 检索 | 1 + 0 | 无 | 降级为空指标上下文 |
| Memory | 1 + 0 | 无 | 降级为空记忆 |
| Analysis 传输错误 | 1 + 1 | 1s + jitter | 明确 `analysis_model_error` |
| Analysis 格式错误 | 1 + 1 | 不必指数退避 | 回传验证字段；仍失败则 `analysis_format_error` |
| Semantic Repair | 最多 1 次 | 无 | 保留 best SQL 或追问/失败 |
| Healer | 依错误类型 0～2 次 | 无固定等待 | 仅执行型 SQL 错误可修复 |
| Response Formatter | 1 + 0，必要时 1 + 1 | 0.25s | 确定性模板 fallback |
| LLM Judge | 1 + 1 | 1s | 报告 judge unavailable，不影响确定性评分 |

该表是起始配置，需要根据 Provider SLO 和 Trace 数据调优，不能再次硬编码成统一常量。

### 5.3 SQL 执行与 Healer 的联动

数据库错误必须先分类：

| 分类 | 是否重试同一 SQL | 是否调用 Healer |
|---|---:|---:|
| 瞬态连接/网络 | 可在剩余预算内 1 次 | 否 |
| 查询超时/资源限制 | 默认否 | 否；应优化或拒绝，不盲改语义 |
| 权限/只读限制 | 否 | 否 |
| 语法/方言函数 | 否 | 是 |
| 未知表/列 | 否 | 是，或先定向重检索 |
| 类型不兼容 | 否 | 是 |
| Governance/Semantic reject | 否 | 使用对应 Repair，不进入 Healer |

Healer 新 SQL 必须重新执行 Semantic Checker、Governance 和破坏性操作检查。

## 6. 端到端 Deadline

新增请求级 deadline，取代“每个阶段各自拥有完整超时”的可叠加方式：

```python
deadline = started_at + QUERY_TOTAL_DEADLINE_SECONDS
stage_budget = min(configured_stage_timeout, deadline - now - reserve)
```

建议配置：

```dotenv
QUERY_TOTAL_DEADLINE_SECONDS=90
QUERY_DEADLINE_RESERVE_SECONDS=3
CONTEXT_FANOUT_TIMEOUT_SECONDS=20
ANALYSIS_ATTEMPT_TIMEOUT_SECONDS=40
FAST_MODEL_ATTEMPT_TIMEOUT_SECONDS=8
REPAIR_ATTEMPT_TIMEOUT_SECONDS=30
RESPONSE_ATTEMPT_TIMEOUT_SECONDS=8
```

这些值只作为第一轮灰度建议，不直接替换现有默认值。必须先观察当前 Provider 的 P50/P95，再按模型角色设置。生产 API、交互 UI 和离线 Benchmark 可以有不同总 deadline，但报告必须保存 profile 名称和实际数值。

## 7. 缓存与复用

### 7.1 可缓存

- graph_id → database description、dialect、Schema 指纹；
- 相同 Schema 指纹下的表/列向量和关系路径；
- 标准 Prompt 静态片段和 JSON Schema；
- 评测 Gold SQL 执行摘要，前提是数据库快照指纹一致；
- 相同问题、相同 Schema 指纹、相同 embedding 模型下的检索结果，可使用短 TTL。

### 7.2 不应直接缓存

- 含用户私有历史、Memory 或用户规则的完整 Prompt；
- 未经作用域隔离的查询结果；
- Healer/Repair 产生但未验证的 SQL；
- 不同数据库快照间的 Gold artifact；
- Provider 原始错误或密钥。

缓存 Key 必须包含 tenant/user scope（适用时）、graph_id、Schema 指纹、模型/Prompt 版本和必要参数。

## 8. Benchmark 的立即优化

### 8.1 两种正式模式

建议 `evaluation/run_bird_mysql.py` 新增：

```text
--evaluation-mode sql-only|end-to-end
```

| 模式 | 运行内容 | 用途 |
|---|---|---|
| `sql-only` | Context、Analysis、Semantic/Governance、只读执行；跳过 Response/持久化 | 模型 Text2SQL 准确率和生成延迟 |
| `end-to-end` | 完整生产链路 | API/事件/响应稳定性和用户体验 |

两个模式必须生成不同 runner 名称和输出目录，不能覆盖后直接横向比较。

### 8.2 BIRD 全部 on-topic 的显式优化

数据集 metadata 可声明：

```json
{"all_questions_on_topic": true, "knowledge_track": "oracle-evidence"}
```

仅当 CLI 同时传入 `--assume-on-topic` 且数据集声明为 true 时，才使用确定性 On-topic 结果跳过 Relevancy。报告必须记录该设置。该模式适合测量 Text2SQL 核心能力，不代表生产链路准确率。

### 8.3 Gold 预检缓存

当前每轮模型测试都会预执行全部 Gold SQL。建议将 Gold artifact 缓存 Key 定义为：

```text
sha256(dataset_version + case_id + normalized_gold_sql
       + database_snapshot_fingerprint + evaluator_version)
```

数据库快照或 evaluator 版本变化时缓存自动失效。缓存中只保存规范化列、行数、有限预览和稳定 hash，不保存无界结果。

### 8.4 Warm-up、Resume 与隔离

- 正式计时前运行 1～3 个不计分 warm-up，预热连接池、模型端点和 embedding；
- `--resume` 只跳过已有且配置指纹一致的成功/失败记录；
- 单模型延迟比较使用 `--max-concurrency 1`；
- 吞吐测试另建 profile，可提高并发，但不得与单题延迟报告混合；
- 用例执行顺序固定或使用同一 seed，避免运行时段偏差；
- Provider 限流导致的重试时间单独报告。

### 8.5 阶段延迟报告

`EvaluationResult` 建议新增：

```python
stage_metrics: dict[str, StageLatency]
model_attempts: dict[str, int]
time_to_first_sql_ms: float | None
time_to_result_ms: float | None
time_to_final_response_ms: float | None
```

Markdown 报告增加：

| Stage | 调用数 | 成功率 | P50 | P95 | 超时 | 重试次数 | 占总耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|

阶段时间必须来自 Pipeline V2 根 Trace 的真实 Stage span，不从客户端文本消息推断。

### 8.6 人工裁定

为语义失败复核增加可选、互斥的主归因：

```python
manual_verdict: Literal[
    "model_error",
    "evaluator_false_negative",
    "gold_ambiguous",
    "dataset_error"
] | None
manual_notes: str | None
```

- `model_error`：题目、Gold 和 evaluator 有效，模型 SQL 确实错误；
- `evaluator_false_negative`：模型结果实际正确但比较器误判；
- `gold_ambiguous`：题目或 Gold 存在多种合理解释；
- `dataset_error`：Gold、Evidence、导入数据或方言转换存在客观错误。

报告同时输出 raw accuracy 和人工校正后的 adjusted accuracy；原始判分不可被人工字段覆盖或删除。

## 9. 实施落点

| 模块 | 建议改动 |
|---|---|
| `api/config.py` | 模型角色、分阶段 attempt timeout、总 deadline 配置 |
| `api/agents/utils.py` | 从全局重试常量迁移到 `RetryPolicy` 和剩余预算 |
| `api/agents/*.py` | 按角色选模型，区分传输/格式/语义重试 |
| `api/pipeline_v2/stages/context.py` | 新增 ContextFanoutStage 和子任务取消 |
| `api/pipeline_v2/defaults.py` | 新阶段组装、角色模型解析和 feature flag |
| `api/pipeline_v2/orchestrator.py` | 请求总 deadline 和 Stage span 指标 |
| `api/pipeline_v2/stages/response.py` | fast/template fallback，SQL-only 可跳过 |
| `api/evaluation/models.py` | evaluation_mode、stage_metrics、attempts、人工裁定 |
| `api/evaluation/runner.py` | sql-only 截止点、Gold cache、paired timing |
| `evaluation/run_bird_mysql.py` | 新 CLI、warm-up、assume-on-topic、resume 指纹 |
| `api/evaluation/report.py` | Stage P50/P95、模式、重试和校正指标 |

### 9.1 配置开关

```dotenv
PIPELINE_CONTEXT_FANOUT_ENABLED=false
PIPELINE_REQUEST_DEADLINE_ENABLED=false
PIPELINE_FAST_RESPONSE_ENABLED=false
ROLE_BASED_MODELS_ENABLED=false
STAGE_RETRY_POLICIES_ENABLED=false
EVALUATION_GOLD_CACHE_ENABLED=false
```

开关应可独立启用，以便逐项消融和回滚。

## 10. 测试矩阵

### 10.1 并发与取消

- Relevancy、Schema、Metric、Memory 确实并发启动；
- off-topic 会取消未完成任务且等待取消收敛；
- Schema 失败终止，Metric/Memory 失败降级；
- CancelledError 不被转换为普通 Provider 错误；
- capability 只释放一次，无后台任务泄漏；
- Context Join 的输出顺序和 Trace 稳定。

### 10.2 Deadline 与重试

- 429/5xx/timeout 按阶段预算重试；
- 鉴权、额度和参数错误不重试；
- `Retry-After` 优先于本地退避；
- 剩余 deadline 不足时不启动下一尝试；
- Relevancy fail-open、Memory/Metric 空降级、Response 模板 fallback；
- Analysis 最终失败返回稳定 error code；
- SDK 重试始终为 0，应用层 attempts 与 Trace 一致。

### 10.3 模型角色

- 每个 Agent 使用正确 role 和 fallback；
- 空的角色配置保持当前 `LLM_MODEL` 行为；
- `LLM_SMALL_MODEL` 的 Graphiti 兼容不被破坏；
- request override 不进入 State/Trace；
- Judge 未配置时不会偷偷使用线上主模型。

### 10.4 Evaluation

- sql-only 不调用 formatter、memory persistence 或 history；
- end-to-end 仍执行完整事件契约；
- assume-on-topic 需要 dataset 声明和 CLI 双重授权；
- Gold cache 在数据库指纹变化时失效；
- stage P50/P95 使用真实 duration；
- resume 配置指纹不一致时拒绝复用；
- raw 与 adjusted accuracy 可同时复现。

## 11. 分阶段实施与实验顺序

### P0-A：先修评测可观测性

1. 在报告中增加真实 Stage duration、模型 attempts 和三类时间点；
2. 增加 `sql-only/end-to-end` 模式；
3. 增加 warm-up、配置指纹和独立输出目录；
4. 用当前架构重新建立 paired baseline。

### P0-B：Context Fan-out

1. 新增 Stage，不替换旧 Stage；
2. 单元测试并发、取消和降级；
3. 在 BIRD SQL-only 模式灰度；
4. 验证准确率不变后再进入 end-to-end 和受控生产流量。

### P0-C：角色模型与分阶段重试

1. 先只路由 Relevancy 和 Response 到 fast；
2. 保持 Analysis 使用当前主模型；
3. 引入 RetryPolicy，但默认参数模拟现有行为；
4. 再逐阶段缩短 attempts 和 timeout；
5. 检查 Provider 错误率、P95 和准确率。

### P1：自适应路径与缓存

1. 接入 Semantic Intent/Checker；
2. 仅复杂或失败题进入 Repair/Replan/Healer；
3. 引入 Gold、Schema 和检索缓存；
4. Response 模板化和可靠异步持久化；
5. 在扩大数据集与生产流量上调优 deadline。

实验时一次只打开一个开关。推荐顺序：评测模式 → Fan-out → fast model → 分阶段 retry → Semantic fast/slow path → cache。

## 12. 验收指标

### 12.1 质量门槛

- BIRD 50 Text2SQL 执行准确率不得低于当前 46%；
- 已通过题目不得出现不可解释回退；
- SQL-only 和 end-to-end 分别与各自 baseline 比较；
- 任何安全、Governance 或破坏性确认测试失败都阻断发布。

### 12.2 延迟门槛

以相同 HY3、同一 50 题 JSONL、MySQL 快照、`max_concurrency=1` 做 paired comparison：

| 指标 | 第一阶段目标 |
|---|---:|
| SQL-only P50 | 相对对应 baseline 降低 ≥ 25% |
| SQL-only P95 | 相对对应 baseline 降低 ≥ 20% |
| End-to-end P50 | 相对当前降低 ≥ 20% |
| Context 关键路径 | 接近各并发子任务最大值，不再是求和 |
| Response fallback | < 1%，且失败不丢 SQL 结果 |
| 超过总 deadline 的请求 | 0；应在 deadline 内返回稳定错误/降级 |
| 孤儿任务和重复 capability release | 0 |

绝对秒数受模型 Provider 影响，因此先用相对目标；积累多个模型基线后再制定服务 SLO。

## 13. 风险与控制

| 风险 | 控制 |
|---|---|
| Fan-out 对 off-topic 请求产生无效检索 | off-topic 立即取消、监控浪费率、可按租户关闭 |
| 小模型误判 Relevancy | fail-open、短规则集、生产抽样 |
| 缩短重试降低瞬态成功率 | 分阶段灰度、错误类型统计、尊重 Retry-After |
| 总 deadline 中断正在执行的线程数据库调用 | 驱动级 timeout、连接回收、不得只取消等待协程 |
| sql-only 指标被误当成生产端到端能力 | 报告、目录和 runner name 强制区分 |
| Gold cache 与数据库不一致 | 快照指纹和 evaluator 版本强制失效 |
| 角色模型配置复杂 | 清晰 fallback、启动校验、报告记录实际解析结果 |

## 14. 回滚

- 关闭 `PIPELINE_CONTEXT_FANOUT_ENABLED` 回到当前串行阶段；
- 关闭 `ROLE_BASED_MODELS_ENABLED` 后所有在线 Agent 继续使用 `LLM_MODEL`；
- 关闭 `STAGE_RETRY_POLICIES_ENABLED` 回到现有重试实现；
- 关闭 request deadline 后保留现有 Stage timeout；
- Evaluation 模式和报告字段保持向后兼容，旧 JSON 仍可读取；
- 回滚不能删除已记录的 Prompt、模型、deadline 和评测模式元数据。

## 15. 完成定义

- Context 的四类任务能并发且具有正确取消/降级语义；
- 每个在线 Agent 有明确模型角色和可审计 fallback；
- 每个阶段使用独立 RetryPolicy，并服从请求总 deadline；
- 快路径通常只运行一次 SQL Analysis；
- sql-only 与 end-to-end Benchmark 都可运行且不会混淆；
- 报告包含 Stage P50/P95、模型 attempts、time-to-SQL 和最终响应时间；
- HY3 50 题 paired benchmark 达到质量和延迟门槛；
- 所有 feature flag 均有测试和可验证回滚路径。

