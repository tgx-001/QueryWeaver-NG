# 19 分阶段交付、测试与回滚计划

> 状态：执行计划；P0/P1 部分工作包已实现。Trace/Governance/Evaluation foundation、Pipeline V2 基础与默认关闭的 `run_query` 灰度、capability/Schema reliability 已有代码和测试，其余工作包仍需独立评审、灰度与回滚验证。当前实施记录见 [20](20-p0-foundation-implementation.md) 与 [21](21-p1-pipeline-capabilities-schema-reliability.md)。

## 1. 交付原则

1. 先测量，再改变行为，再重构结构。
2. 每个工作包都有独立功能开关、测试和回滚方法。
3. 同一工作包不得同时大规模修改模型、Prompt、检索和架构。
4. 先以 observe 模式验证误报，再 enforce。
5. 线上与评测复用执行内核。
6. 安全兼容测试失败时不得发布。
7. 文档与代码在同一 PR 更新。

## 2. 工作包总览

| 工作包 | 交付物 | 推荐顺序 | 行为变化 |
|---|---|---:|---|
| WP0 基线冻结 | 当前测试结果、核心配置快照、初始数据集清单 | 1 | 无 |
| WP1 Trace 与评测骨架 | Context、Trace、Dataset、Runner、确定性 Evaluator | 2 | 默认无 |
| WP2 可观测 Provider | Span、Metric、错误分类、脱敏 | 3 | 默认仅新增观测 |
| WP3 SQL Inspector | AST 特征、Policy observe 模式 | 4 | 默认不拒绝 |
| WP4 SQL enforce/repair | 策略阻断、受约束修复、重新治理 | 5 | 灰度改变 |
| WP5 Pipeline V2 | Stage、Orchestrator、旧事件适配 | 6 | 开关控制 |
| WP6 Capability 接口 | SqlRunner、SchemaExtractor/Index、DialectAdapter | 7 | 内部重构 |
| WP7 Schema 可靠性 | Job、失败分类、重试/续跑、一致性检查 | 8 | 管理流程增强 |
| WP8 状态平台 | ConversationStore、verified memory、ArtifactStore | 9 | 可选启用 |
| WP9 可选 RLS | 数据库原生策略集成和 AST 验证 | 条件触发 | 安全行为变化 |

## 3. WP0：基线冻结

### 3.1 任务

- 运行并保存当前 unit、integration、全量 pytest 结果；
- 记录 Python、依赖锁、Neo4j、Chroma、数据库和模型版本；
- 选取至少一个 PostgreSQL fixture，定义首批 smoke 用例；
- 保存当前 P50/P95、模型请求数、SQL 成功率和 Healing 触发情况；
- 收集历史已知错误，形成 regression backlog；
- 明确数据集和报告中不得出现的敏感字段。

### 3.2 退出条件

- 基线可重复；
- fixture 有重建脚本或结构版本；
- smoke 用例有唯一 ID 和维护人；
- 当前已知失败被记录，而不是在新实现中误判为回退。

## 4. WP1：Trace 与评测骨架

### 4.1 建议 PR 切分

1. `QueryExecutionContext`、`PipelineTrace`、内存 Trace collector；
2. 现有事件到 Trace 的适配器；
3. Dataset/SqlTestCase/SqlExecutionArtifact；
4. 结果规范化和等价 Evaluator；
5. Runner、JSON report 和 CLI；
6. smoke 数据集与 CI 非阻断任务；
7. ComparisonReport 和门禁阈值。

### 4.2 验收

- 不改变 QueryResult 和事件；
- 同一 case 能重复执行；
- ground truth 和 agent SQL 使用相同 SqlRunner；
- 报告能定位初始 SQL、重探索、Healing 和最终 SQL；
- 敏感信息扫描通过。

### 4.3 回滚

Trace collector 使用 NoOp；移除 CI 任务即可，不涉及存储迁移。

## 5. WP2：可观测与审计

### 5.1 建议 PR 切分

1. Provider 协议、Logging/NoOp 实现；
2. HTTP/SDK request_id 与根 Span；
3. 模型、检索、执行、持久化子 Span；
4. 稳定错误码和 RedactionPolicy；
5. Metric 和基础仪表盘；
6. 破坏性确认与管理操作 Audit。

### 5.2 灰度

- 先只在测试/开发开启详细 Trace；
- 生产成功请求低比例采样，错误全量；
- Audit 独立开启，不受 Trace 采样影响；
- 对标签基数和日志量设置预算。

### 5.3 回滚

Provider 切换 NoOp；Audit 若作为安全要求则不能静默关闭，应回到上一稳定版本。

## 6. WP3/WP4：SQL 治理

### 6.1 WP3 observe

- 实现 SqlInspector、签名和特征；
- 复用现有破坏性检测；
- 实现明确的复杂度和 Schema 规则；
- 只记录 decision/violation，不阻止 SQL；
- 用评测和受控流量统计误报。

退出条件：每个高频规则有回归用例；误报可解释；Inspector 对三方言不崩溃。

### 6.2 WP4 enforce

- 先启用解析、安全和明确复杂度规则；
- 再启用有足够数据支持的语义规则；
- 增加 Governance Repair；
- 所有 repaired/healed SQL 重新检查；
- 最后启用 best SQL/skeleton freeze。

### 6.3 发布门禁

- 安全数据集 100% 通过；
- core 通过率不低于基线；
- 新增策略拒绝有可读 reason_code；
- P95 和模型调用次数在预算内；
- 开关可按规则或全局关闭。

## 7. WP5：Pipeline V2

### 7.1 Strangler 迁移

```text
Route / SDK
   │
   ▼
QueryFacade
   ├─ PIPELINE_V2_ENABLED=false ─► legacy run_query
   └─ PIPELINE_V2_ENABLED=true  ─► PipelineOrchestrator
```

先让 Facade 统一创建 Context 和 EventSink，再逐个迁移 Stage。旧流程在 V2 默认开启并稳定至少一个发布周期后再删除。

### 7.2 阶段顺序

1. DatabaseContext；
2. Relevancy；
3. Schema/Metric Retrieval；
4. Memory；
5. Analysis/Replan；
6. Governance；
7. Execution/Healing；
8. Response/Persistence。

每提取一个 Stage，都运行旧/新 golden trace 对比。

### 7.3 兼容门禁

- 旧客户端忽略新事件并正常完成；
- 原事件顺序、最终 SQL、确认和错误码兼容；
- SDK QueryResult 平铺字段保持；
- 后台持久化语义保持；
- `PIPELINE_V2_ENABLED=false` 无数据回滚要求。

## 8. WP6/WP7：接口与 Schema 可靠性

### 8.1 Capability 接口

按 Adapter 模式包装现有 loader，不先修改实现。建立三方言共用契约测试后，再把 Pipeline 调用从 class static method 切到 SqlRunner/SchemaExtractor。

### 8.2 Schema Job

- 先增加 Job 状态和进度，不改变提交方式；
- 再增加 transient retry、相同错误熔断和一致性检查；
- 续跑必须基于源结构哈希；
- active snapshot/version 切换另立设计评审和迁移计划。

### 8.3 回滚

Adapter 可回到旧 loader 调用；Job 记录是附加数据。若引入 snapshot version，必须提供双读和旧版本恢复，不能只依赖代码回滚。

## 9. WP8：状态平台

推荐顺序：

1. ConversationStore 接口和内存实现；
2. 服务端实现与可选 conversation_id；
3. request_id 幂等；
4. verified memory 状态和反馈接口；
5. ResultArtifactStore 本地 Adapter；
6. 对象存储实现和迁移工具。

每项独立开关。不开启 ConversationStore 时继续接受客户端历史；ArtifactStore 默认 local 时保持现有路径和 CSV 行为。

## 10. 测试矩阵

| 测试层 | 目标 | 外部依赖 |
|---|---|---|
| 纯单元 | Inspector、Policy、Stage、状态、脱敏、结果等价 | 无 |
| 契约 | SqlRunner、SchemaExtractor、ArtifactStore、ConversationStore | 可使用容器/fixture |
| 集成 | Stores、Schema 同步、Pipeline、历史、记忆 | Neo4j/Chroma/测试 DB |
| 端到端 | HTTP/SDK、流事件、真实模型和数据库 | 完整环境 |
| 评测 | 正确率、语义、性能、模型比较 | 数据集与隔离 DB |
| 故障注入 | 超时、限流、部分提交、Provider 故障 | Fake/代理 |
| 安全 | SQL、租户、认证、下载、RLS | 隔离环境 |

### 10.1 每个 PR 的最低验证

- 受影响模块单元测试；
- 全量 unit；
- 相关 integration；
- smoke evaluation；
- pylint；
- 文档链接和配置示例检查。

涉及 Pipeline、治理、loader、Stores 或公开契约时必须运行全量测试和相关 E2E。

## 11. 风险登记

| 风险 | 影响 | 缓解 |
|---|---|---|
| 评测 fixture 过小 | SQL 偶然等价，虚假提升 | 扩大数据分布，增加形态规则和历史缺陷 |
| LLM Judge 不稳定 | 报告波动 | 确定性 evaluator 为主，固定版本和 Prompt |
| 治理误报 | 正确 SQL 被拒绝 | observe、单规则开关、issue tag 和灰度 |
| 重构改变事件顺序 | 前端/SDK 兼容问题 | Legacy adapter、golden trace、双路径 |
| Trace 泄密 | 安全事故 | 集中脱敏、默认摘要、自动密钥扫描 |
| 指标高基数 | 监控成本和性能问题 | 标签白名单，不把 ID/文本作为 tag |
| Schema 部分提交 | 图与向量不一致 | 版本/一致性检查、恢复 Job、故障注入 |
| 多实例本地 CSV | 下载失败 | ArtifactStore 和对象存储 |
| 状态重复 | Conversation/Memory/History 混乱 | 明确权威源和生命周期 |
| 应用 RLS 绕过 | 跨租户数据泄露 | 数据库原生 RLS、AST、参数绑定、负面测试 |

## 12. 发布与回滚检查表

### 发布前

- 数据库/模型/存储版本已记录；
- schema 和配置迁移已演练；
- 全量测试、smoke/core/regression 通过；
- 安全数据集零失败；
- 新指标和告警已存在；
- 功能开关默认值和灰度范围已确认；
- 回滚版本与命令已验证；
- 文档、Runbook 和错误码表已更新。

### 发布后

- 对比请求成功率、P50/P95、模型超时、策略拒绝、Healing 和重探索；
- 检查 Trace/Audit 是否完整且无敏感数据；
- 检查 Neo4j/Chroma/Artifact 一致性；
- 观察一段完整业务周期后再扩大灰度；
- 任何安全回归立即关闭相关行为或回滚。

### 回滚

- 优先关闭单规则/单 Stage/单 provider 开关；
- Pipeline V2 回到 legacy；
- 保留新增可选字段，旧代码必须忽略；
- 数据迁移只能使用已验证的反向迁移或双读，不做临时删除；
- 回滚本身写入 Audit 和发布记录。

## 13. 总完成定义

- 有持续维护的 Text2SQL 数据集和版本化基线；
- 所有 SQL 在执行前经过统一 Inspector/Policy；
- request_id 可还原完整阶段和错误；
- `run_query()` 职责已拆分，线上和评测共用 Orchestrator；
- 三种数据库通过统一 Capability 契约测试；
- Schema 同步有状态、错误分类和恢复路径；
- Conversation、Memory、History、Audit 和 Artifact 边界明确；
- 灰度、兼容、隐私、回滚和 Runbook 均通过发布演练。
