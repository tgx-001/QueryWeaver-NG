# 22 语义层 P0/P1 建设方案

> 状态：已接受的改进方案，待分阶段实施。本文面向 QueryWeaver-NG 当前 Pipeline V2、指标层、Schema 检索、SQL Governance 和 BIRD 评测框架，定义问题语义到 SQL 语义之间的显式契约。

## 1. 背景与基线

现有系统已经具备以下基础：

- Schema 经 Neo4j 保存关系、经 Chroma 进行表和列的语义召回；
- `api/metrics/` 可以保存指标、同义词、口径、公式和 SQL 模板，并在开启 `METRICS_ENABLED` 后与 Schema 并发检索；
- `AnalysisAgent` 使用结构化输出生成 SQL，并在 `query_analysis` 中描述输出、粒度、指标、排序和过滤；
- Pipeline V2 在 SQL 执行前运行 SQL Governance，执行失败后进入 Healer；
- 评测框架可以按执行结果等价性、端到端结果、难度和 issue tag 输出报告。

这些能力仍然分散在 Prompt、Schema 文本、指标文本和 AST 检查中。当前没有一个稳定的数据结构同时回答：用户到底要求哪些输出、以什么粒度统计、使用什么业务口径、过滤条件来自哪里、为什么选择这条 Join 路径，以及生成 SQL 是否完整覆盖了这些要求。

HY3 的 BIRD Mini-Dev MySQL 50 题基线为：

| 指标 | 当前值 |
|---|---:|
| Text2SQL 执行准确率 | 46.00%（23/50） |
| easy | 66.67%（10/15） |
| medium | 48.00%（12/25） |
| hard | 10.00%（1/10） |
| 结果行内容不匹配 | 13 |
| 行数不匹配 | 7 |
| 列不匹配 | 5 |
| 意外 follow-up / 无 SQL | 2 |

失败样例集中体现了以下语义缺口：

- 输出列多选、少选或将多个要求错误合并为一个表达式；
- `COUNT(*)`、`COUNT(id)` 和 `COUNT(DISTINCT id)` 的实体粒度混淆；
- Join 路径选择错误，或 Join 后重复放大导致聚合错误；
- 时间条件只作用于外层查询而没有作用于基准子查询；
- 百分比、增长率、阈值和分母口径理解错误；
- `AND/OR` 作用域、过滤条件范围或条件列选择错误；
- 对本应可翻译的问题过早触发追问。

该基线只用于确定改进方向。每条失败仍需保留人工复核入口，区分真实模型错误、评测器误判、Gold 歧义和数据集错误。

## 2. 建设目标与边界

### 2.1 目标

1. 把用户问题解析成稳定、可验证、可追踪的 `SemanticIntent`，而不是只保存在自由文本 `query_analysis` 中。
2. 将 Schema、关系、指标、Evidence、用户规则、历史和字段值映射合成为带来源的 `SemanticContext`。
3. 在 SQL 执行前检查输出列、粒度、聚合、过滤、排序、Join 路径和业务口径是否覆盖语义意图。
4. 将语义缺口交给定向重检索、追问或受约束修复，而不是让 Healer 对所有失败盲目重写 SQL。
5. 所有能力先以 observe 模式进入 Trace 和评测，再逐条启用 enforce。
6. 线上与 Benchmark 共用同一语义解析、检索和检查实现。

### 2.2 不包含

- 不使用 LLM Judge 取代执行结果等价评测；
- 不在 P0 建设完整企业级本体或自然语言知识图谱；
- 不允许语义层绕过 Schema、安全治理、写操作确认或数据库权限；
- 不在没有回归数据的情况下自动改写生产 SQL；
- 不把 BIRD 的 Gold SQL 或题目答案注入在线生成链路。

## 3. 目标架构

```mermaid
flowchart LR
    Q[问题/历史/Evidence] --> R[Semantic Context Builder]
    S[Schema/关系/字段值] --> R
    M[指标/业务术语/用户规则] --> R
    R --> I[Semantic Intent Parser]
    I --> A[AnalysisAgent: 计划与 SQL]
    A --> C[Semantic Conformance Checker]
    C -->|通过| G[SQL Governance]
    C -->|缺少 Schema| X[定向重检索]
    C -->|可修复| P[Semantic Repair]
    C -->|真实歧义| F[Follow-up]
    X --> A
    P --> C
    G --> E[SQL 执行]
    E -->|数据库错误| H[Healer]
    H --> C
    E --> O[结果/评测/Trace]
```

语义层不替代 SQL Governance。两者边界如下：

| 层 | 主要输入 | 主要职责 | 典型输出 |
|---|---|---|---|
| 语义层 | 问题、Evidence、Schema、指标、规则 | 明确输出、粒度、指标、过滤、排序、Join 意图及来源 | `SemanticIntent`、语义违规 |
| SQL Governance | SQL AST、方言、Schema、部署策略 | 解析、安全、复杂度、Schema 一致性和可确定 AST 规则 | allow/observe/repair/reject |
| Healer | 数据库执行错误、当前 SQL、有限 Schema | 修复语法、方言、表列名、类型等执行错误 | healed SQL |

任何 Semantic Repair 或 Healer 产生的新 SQL，都必须重新经过语义一致性检查和 SQL Governance。

## 4. 核心数据契约

建议在 `api/semantic/models.py` 新增不可变 Pydantic 模型。字段均应限制长度和数量，进入 Trace 时只保存摘要。

```python
class SemanticSource(BaseModel):
    kind: Literal[
        "question", "evidence", "schema", "relationship",
        "metric", "user_rule", "history", "memory"
    ]
    source_id: str | None = None
    confidence: float = Field(ge=0, le=1)


class SemanticProjection(BaseModel):
    expression_kind: Literal["column", "metric", "aggregate", "derived"]
    requested_name: str
    resolved_expression: str | None = None
    source: SemanticSource


class SemanticPredicate(BaseModel):
    subject: str
    operator: str
    value: str | int | float | bool | None
    value_type: str | None = None
    scope: Literal["row", "group", "window", "subquery"] = "row"
    source: SemanticSource


class SemanticMetric(BaseModel):
    name: str
    caliber: str | None = None
    formula: str | None = None
    numerator: str | None = None
    denominator: str | None = None
    aggregation: str | None = None
    source: SemanticSource


class SemanticIntent(BaseModel):
    operation: Literal["select", "insert", "update", "delete"]
    projections: list[SemanticProjection]
    entity_grain: list[str]
    group_by: list[str]
    metrics: list[SemanticMetric]
    predicates: list[SemanticPredicate]
    ordering: list[str]
    limit: int | None = None
    tie_policy: Literal["single", "all", "unspecified"] = "unspecified"
    required_entities: list[str]
    preferred_join_path: list[str]
    ambiguity_codes: list[str]
    missing_semantics: list[str]
    confidence: float = Field(ge=0, le=1)


class SemanticViolation(BaseModel):
    rule_id: str
    severity: Literal["info", "warning", "error"]
    intent_path: str
    sql_evidence: str | None = None
    message_for_model: str
    repairable: bool = False
```

### 4.1 来源优先级

存在冲突时不能依靠 Prompt 中的自然语言顺序隐式决定。建议采用以下优先级，并将冲突写入 Trace：

1. 系统安全、输出契约和数据库方言；
2. 当前数据库 Schema 和关系事实；
3. 用户当前问题中的明确要求；
4. 当前请求 Evidence/`instructions` 中的业务映射和公式；
5. 已发布指标口径和用户业务规则；
6. 已确认的对话历史；
7. 查询记忆和相似成功案例；
8. 模型常识。

低优先级来源不能覆盖高优先级事实。Schema 只能证明对象存在和关系结构，不能单独发明业务口径；Evidence 可以定义枚举含义和公式，但不能引用不存在的表列。

## 5. P0：最小可用语义闭环

P0 目标是以低风险方式建立显式语义契约和观测能力，默认不增加额外 LLM 调用。

### 5.1 P0-A：结构化 Intent

扩展 `AnalysisResponse`，增加 `semantic_intent`。AnalysisAgent 在同一次模型调用中同时返回计划和 SQL，避免拆成“规划模型 + SQL 模型”两次串行调用。

兼容策略：

- 新字段初期可选；缺失时从当前 `query_analysis` 和 SQL AST 尽力生成摘要；
- Pipeline V2 内部只消费结构化字段；旧客户端仍接收原有事件和 `QueryResult`；
- 报告记录 `prompt_version`、`intent_contract_version` 和是否使用 fallback；
- `is_sql_translatable=false` 时，Intent 仍应描述已确认部分和真正缺失项。

### 5.2 P0-B：Semantic Context Builder

新增 `api/semantic/context.py`，将现有上下文统一为有来源、有预算的结构：

- Schema 表、列、类型、主外键和候选 Join 路径；
- BIRD/调用方传入的 `instructions`，解析为字段值映射、公式、同义词和约束；
- 已发布 Metric 及其默认口径；
- 用户规则、有限对话历史和可选记忆；
- Schema 中已有的枚举值、示例值或允许值。

P0 不额外扫描业务表获取高基数字段值。只使用 Schema 抽取阶段已经安全保存的有限值摘要，避免隐私泄露和查询放大。

### 5.3 P0-C：确定性语义检查

新增 `api/semantic/checker.py`，优先实现可由 Intent 与 AST 明确判断的规则：

| 规则 | 判断内容 | 默认行为 |
|---|---|---|
| `semantic.projection.coverage` | SQL 输出是否完整且没有无关额外列 | observe |
| `semantic.grain.match` | GROUP BY/行粒度是否符合请求粒度 | observe |
| `semantic.aggregate.match` | COUNT/SUM/AVG/DISTINCT 是否符合意图 | observe |
| `semantic.filter.coverage` | 明确过滤条件是否存在且作用域正确 | observe |
| `semantic.order_limit.match` | Top/最值/排名是否具备正确 ORDER/LIMIT | observe |
| `semantic.join.path` | Join 是否沿已知关系且覆盖必要实体 | observe |
| `semantic.join.multiplicity` | Join 后聚合是否存在明显重复计数风险 | warning |
| `semantic.metric.caliber` | 公式、分子、分母和默认口径是否一致 | observe |
| `semantic.boolean.precedence` | AND/OR 是否需要括号以保持条件作用域 | observe |
| `semantic.time.scope` | 时间条件是否覆盖问题要求的外层/子查询范围 | observe |

检查器只对能证明的差异报错。无法确定时输出 warning 或 ambiguity，不自动否决 SQL。

### 5.4 P0-D：与重检索、追问、Repair、Healer 联动

语义检查结果按根因路由：

| 根因 | 路由 |
|---|---|
| 所需表列没有进入候选 Schema | 定向重检索一次 |
| 问题缺少必要口径或过滤值 | Follow-up |
| SQL 漏列、错聚合、错过滤作用域，但 Intent 清晰 | Semantic Repair，最多一次 |
| SQL 语法/方言/未知列导致数据库报错 | Healer |
| 权限、连接、限流或超时 | 不让 Healer 改 SQL，进入基础设施错误路径 |

Semantic Repair 输入只包含问题、Intent 摘要、当前 SQL、相关 Schema 和具体违规；禁止重新自由规划无关部分。修复后再次运行 Semantic Checker 和 Governance。

### 5.5 P0-E：Trace 和评测标签

新增摘要事件或 Trace metadata：

```json
{
  "stage": "semantic_validation",
  "intent_version": "semantic-intent-v1",
  "status": "warning",
  "violations": [
    {"rule_id": "semantic.projection.coverage", "severity": "error"}
  ],
  "repair_attempts": 0
}
```

不得写入完整 Prompt、数据库结果或高敏感字段值。评测新增 issue tag：

- `semantic:projection_mismatch`；
- `semantic:grain_mismatch`；
- `semantic:aggregate_mismatch`；
- `semantic:filter_scope_mismatch`；
- `semantic:join_path_mismatch`；
- `semantic:metric_caliber_mismatch`；
- `semantic:unexpected_followup`。

这些标签用于解释失败，不在 observe 阶段直接覆盖执行等价判定。

## 6. P1：可运营的业务语义层

### 6.1 P1-A：语义目录

在现有 Metric/MetricCaliber 之上增加以下可审核对象：

| 节点 | 示例 | 作用 |
|---|---|---|
| `BusinessEntity` | 客户、订单、比赛、球员 | 连接自然语言实体与主表/主键 |
| `BusinessTerm` | 活跃、已支付、高价值 | 保存术语、同义词和定义 |
| `ValueMapping` | 女性 → `gender='F'` | 保存枚举、代码和值的映射 |
| `RelationshipMeaning` | 客户拥有账户 | 标注 Join 方向、基数和业务含义 |
| `TimeSemantics` | 订单年份取 `created_at` | 明确业务时间字段和时区 |

建议 Neo4j 保存权威关系，Chroma 保存可检索文本。所有导入必须经过 preview、人工确认、版本和来源审计；不能从模型输出直接发布。

### 6.2 P1-B：混合召回与候选 Join 路径

将当前表/列向量召回扩展为：

1. 精确名称、同义词和 Evidence 映射；
2. Schema 表/列向量；
3. 指标和业务术语向量；
4. Neo4j 关系路径扩展；
5. 基于问题覆盖度、路径长度和来源置信度的确定性融合排序。

输出不仅包含表集合，还包含前若干条候选 Join 路径及每条路径的来源。默认不让 LLM 在整个 Schema 中自由猜 Join。

### 6.3 P1-C：自适应候选和语义修复

仅在以下条件触发第二候选或修复，避免所有请求都增加模型调用：

- Intent 置信度低于阈值；
- Semantic Checker 出现可修复 error；
- 多条 Join 路径得分接近；
- hard 标签或复杂度特征命中窗口、嵌套聚合、增长率、比较分母等模式；
- 首次执行成功但语义违规仍存在。

候选排序依据应包含：语义违规数量、Schema 覆盖、执行成功、结果形态和 SQL 复杂度。不得使用 Gold 结果选择线上候选。

### 6.4 P1-D：验证过的示例记忆

只把以下 SQL 加入可复用示例库：

- 线上经用户确认或人工审核；
- Benchmark 中来自训练/开发允许分区，且与正式测评分区隔离；
- Schema 指纹、问题模式、Intent 和 SQL 均可追踪；
- Schema 变更后自动标记 stale，重新验证后才能召回。

失败 SQL、未审核的 Healer 输出和测试 Gold SQL不得进入生产记忆。

## 7. Pipeline V2 落点

建议目标阶段顺序为：

```text
database_context
  → context_fanout（relevancy/schema/metric/memory）
  → semantic_context
  → analysis_and_replan（同时输出 SemanticIntent + SQL）
  → semantic_validation
  → sql_governance
  → execution_and_healing（healed SQL 回到 semantic_validation）
  → response_and_persistence
```

建议文件变更：

| 文件/模块 | 责任 |
|---|---|
| `api/semantic/models.py` | SemanticContext、Intent、Violation 契约 |
| `api/semantic/context.py` | 多来源上下文融合与来源优先级 |
| `api/semantic/checker.py` | Intent 与 SQL AST 的确定性检查 |
| `api/semantic/repair.py` | 受约束语义修复接口 |
| `api/pipeline_v2/stages/semantic.py` | Pipeline Stage 和路由 |
| `api/agents/analysis_agent.py` | 同次调用输出结构化 Intent |
| `api/metrics/` | P1 语义目录、版本和审核扩展 |
| `api/evaluation/` | 语义标签、规则命中和增量报告 |

## 8. 配置与灰度

建议新增配置，所有新行为默认关闭：

```dotenv
SEMANTIC_LAYER_ENABLED=false
SEMANTIC_LAYER_MODE=observe          # observe | enforce
SEMANTIC_INTENT_VERSION=semantic-intent-v1
SEMANTIC_REPAIR_ENABLED=false
SEMANTIC_REPAIR_MAX_ATTEMPTS=1
SEMANTIC_MAX_CONTEXT_CHARS=16000
SEMANTIC_MAX_JOIN_PATHS=5
SEMANTIC_VALIDATED_MEMORY_ENABLED=false
```

灰度顺序：

1. 只生成 Intent 和 Trace，不改变 SQL；
2. 在 BIRD 50、后续 200+ 样本和生产影子流量上统计规则精度；
3. 对高置信规则开启 warn，不修复；
4. 对 projection、明确过滤遗漏等高精度规则启用一次 Repair；
5. 最后才考虑对歧义和业务口径规则 enforce；
6. 任一阶段可通过单一开关回到现有 Pipeline V2。

## 9. 测试矩阵

### 9.1 单元测试

- Intent 模型长度、枚举、来源和置信度校验；
- 问题/Evidence/指标/规则冲突时的优先级；
- 输出列多选、少选和表达式合并；
- COUNT/DISTINCT、Join 放大和聚合粒度；
- 子查询时间条件、分子分母条件和 AND/OR 括号；
- Top N、极值、ties 和窗口排序；
- 敏感值不进入 Trace。

### 9.2 集成测试

- Intent → Analysis → Semantic Checker → Governance → Execution 完整闭环；
- 重检索仅在缺 Schema 时触发且最多一次；
- Semantic Repair 和 Healer 结果都会重新检查；
- Governance reject 不能被 Repair/Healer 绕过；
- 关闭开关时与当前 V2 事件和结果兼容。

### 9.3 评测与消融

至少保留以下四组，使用相同模型、数据集、数据库快照和并发：

1. 当前 V2 + Governance Observe；
2. 仅 Semantic Intent Observe；
3. Intent + Checker Observe；
4. Intent + Checker + 一次 Repair。

不能同时修改模型、Prompt、检索和修复后直接归因给语义层。

## 10. 建议验收门槛

| 指标 | P0 建议门槛 | P1 建议门槛 |
|---|---:|---:|
| 已通过用例回退 | 0 个，或经人工确认的评测误判 | 不超过基线 1 个且有明确收益说明 |
| 语义规则人工精度 | ≥ 95% 后才允许 enforce | 各规则独立达标 |
| BIRD 50 执行准确率 | 不低于 46%，目标提升 ≥ 5 个百分点 | 在扩大集上持续显著提升 |
| unexpected follow-up | 不高于当前 2/50 | 持续下降 |
| Semantic Repair 次数 | 每题最多 1 次 | 仅自适应复杂题可放宽 |
| 语义层本地检查延迟 | P95 < 150 ms（不含外部检索/LLM） | P95 < 250 ms |
| Trace 敏感信息 | 0 泄漏 | 0 泄漏 |

## 11. 风险与控制

| 风险 | 控制措施 |
|---|---|
| Intent 与 SQL 同由一个模型生成，可能共同犯错 | 确定性 AST 对照、来源证据、执行评测和人工抽样 |
| 语义规则误报降低准确率 | observe-first、规则级开关、单条规则独立门禁 |
| 语义上下文过长反而干扰模型 | 来源排序、字符预算、只注入命中片段 |
| 指标或术语过期 | 版本、Schema 指纹、审核状态和 stale 标记 |
| Repair 改坏原本正确 SQL | best SQL、一次预算、差异约束、回归比较 |
| BIRD 特化污染生产 | Benchmark Evidence 与生产语义目录隔离存储和配置 |

## 12. 完成定义

- Pipeline State 中存在版本化 `SemanticContext` 和 `SemanticIntent`；
- 每次 SQL 执行前都能生成语义一致性摘要；
- 至少覆盖 projection、grain、aggregate、filter、join、time 六类规则；
- Semantic Repair、Healer 和重规划输出都重新经过检查；
- observe/enforce 具有相同 Trace，规则可单独开关；
- 报告可按语义 issue tag、难度和数据库聚合；
- 关闭语义层后行为回退到当前 Pipeline V2；
- BIRD 与生产数据不会交叉写入示例记忆。
