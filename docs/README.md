# QueryWeaver-NG 文档索引

本文档集描述当前实现与仍在设计中的演进方案。代码与自动化测试是运行行为的最终依据；修改设计或代码时应同步更新受影响文档。

| 文档 | 内容 | 主要代码 |
|---|---|---|
| [01 项目概述](01-overview.md) | 架构、边界、主路径和安全模型 | api、app |
| [02 存储层](02-storage-layer.md) | Neo4j、Chroma、四个集合、生命周期 | api/storage |
| [03 Schema 提取](03-schema-extraction.md) | 连接发现、加载器、刷新、结果行限制 | api/core、api/loaders |
| [04 检索层](04-retrieval-layer.md) | 两路径三阶段 schema 检索 | api/graph.py |
| [05 编排](05-replanning-loop.md) | Text2SQL 流程、重探索、执行和确认 | api/core/text2sql.py |
| [06 智能体](06-agents.md) | Agent 职责、模型调用和 JSON 契约 | api/agents |
| [07 记忆](07-memory-system.md) | Graphiti 与查询记忆的隔离和清理 | api/memory |
| [08 API 与事件](08-api-events.md) | /api/v1、认证、流、指标和历史 | api/routes |
| [09 配置与错误](09-config-errorhandling.md) | .env、模型、超时和稳定错误 | api/config.py |
| [10 测试与验证](10-testing-milestones.md) | pytest、构建和手工验收 | tests、app |
| [11 指标层](11-metrics-layer.md) | 指标文档、审核、双存储和查询注入 | api/metrics |
| [12 整改记录](12-review-remediation-round-1.md) | 已实施整改与已知边界 | 全项目 |
| [13 改进总览](13-improvement-roadmap.md) | 后端目标架构、优先级、兼容原则和全局验收 | 路线图，部分工作包已落地 |
| [14 评测体系](14-evaluation-quality-system.md) | Text2SQL 数据集、执行等价、报告比较和 CI 门禁 | P0 评测骨架已落地，质量门禁仍规划 |
| [15 SQL 治理](15-sql-semantic-governance.md) | AST 检查、语义规则、最佳 SQL 与受约束修复 | P0 基础治理已落地，Repair/RLS 仍规划 |
| [16 可观测与审计](16-observability-audit.md) | 请求 Trace、指标、审计、脱敏与保留策略 | P0 Trace/Provider 已落地，Audit/OTel 仍规划 |
| [17 管线重构](17-pipeline-adapter-refactor.md) | Stage 编排、事件兼容和能力接口拆分 | P1 基础 Stage/灰度已落地，完整迁移仍规划 |
| [18 状态与存储](18-state-memory-storage.md) | Schema 状态、会话、验证记忆、Artifact 与可选 RLS | P1 capability/Schema Job 已落地，其余仍规划 |
| [19 交付计划](19-delivery-plan.md) | 工作包、测试矩阵、灰度、风险与回滚 | P0/P1 部分工作包已落地 |
| [20 P0 Foundation 落地](20-p0-foundation-implementation.md) | 已实现的 Context/Trace、SQL Governance 与离线评测骨架 | api/observability、api/governance、api/evaluation |
| [21 P1 Pipeline/Capability/Schema Reliability 落地](21-p1-pipeline-capabilities-schema-reliability.md) | V2 八阶段、双通道交付、opaque capability、Schema Job 与灰度边界 | api/pipeline_v2、api/capabilities、api/schema_jobs |
| [22 语义层 P0/P1 建设](22-semantic-layer-improvement-plan.md) | SemanticContext/Intent、语义检查、语义目录、受约束修复与验收 | 设计方案，待实施 |
| [23 提示词优化](23-prompt-engineering-improvement-plan.md) | Prompt 版本、结构化 Intent、动态示例、分 Agent 契约与 A/B | 设计方案，待实施 |
| [24 低延迟与评测优化](24-low-latency-and-evaluation-plan.md) | Context 并行、模型角色、分阶段重试、deadline 与 Benchmark 模式 | 设计方案，待实施 |
| [25 Schema 检索融合与 fallback](25-schema-retrieval-fusion-and-fallback.md) | 表/列向量 RRF、Connector 拓扑预算、Analysis 定向重检索与条件式 Neighbor | 设计方案，待实施 |

## 快速阅读

- 了解整体：01 → 02 → 03 → 04 → 05。
- 集成前端或外部客户端：08 和 09。
- 调整模型、记忆或业务指标：06、07、11。
- 发布前验证：10，随后查看 12 中仍需关注的边界。
- 规划下一阶段后端改进：先读 13，再按 14 → 16 → 15 → 17 → 18 → 19 评审和实施；当前 P1 实施边界见 21。
- 查看当前 P0 已落地范围、开关、评测 CLI 与未实现边界：20。
- 查看当前 P1 V2、capability、Schema Job、灰度与回滚边界：21。
- 实施下一轮准确率与延迟优化：按 22 → 23 → 24 阅读；实际编码建议先完成 24 的评测可观测性，再依次消融验证语义层、Prompt 和低延迟开关。
- 调整 Schema 召回数量、融合排序或重探索：先读 04/05 的当前实现，再读 25 的目标方案；25 是 22 中“定向重检索”的具体落地设计。

## 设计与实施状态说明

13～19 同时包含路线图和已落地工作包，表格中的状态列是当前边界；它们不能替代代码与测试。20 记录 P0 foundation，21 记录 P1 pipeline/capability/schema reliability。22～25 是基于当前 BIRD 基线形成、尚未编码的下一轮方案。建议实施顺序仍是先建立评测与 Trace 基线，再引入 SQL 治理，随后拆分管线和数据库能力接口，最后扩展语义、Prompt、Schema 检索、延迟、会话、记忆和结果存储。每项提案都要求功能开关、兼容测试、质量门禁和回滚路径。

## 关键当前决策

| 主题 | 当前结论 |
|---|---|
| API | /api/v1 为稳定接口；根路径仅兼容旧客户端 |
| 存储 | Neo4j 负责关系与权威结构，Chroma 负责向量检索；固定四个集合 |
| 模型 | 统一 OpenAI-compatible 协议；用户配置 Key、Base URL 和原始模型名 |
| 隔离 | schema/指标按 graph_id，查询记忆按 graph_id 加 user_id，Graphiti 按哈希 group_id |
| 历史 | 成功最终查询写 Neo4j 元数据和本地 CSV，受用户所有权保护 |
| 安全 | Cookie 请求使用 CSRF；破坏性 SQL 需要确认；数据库权限是最终执行边界 |
