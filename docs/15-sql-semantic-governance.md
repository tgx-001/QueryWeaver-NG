# 15 SQL 语义治理与受约束修复

> 状态：设计提案。本文在现有 sqlglot 破坏性操作检测和 HealerAgent 之上增加确定性语义治理，不替代数据库最小权限。

## 1. 当前能力与缺口

> 相关代码：`api/core/pipeline.py:286-378`、`api/core/text2sql.py:566-686`、`api/agents/analysis_agent.py:29-407`、`api/agents/healer_agent.py:17-291`。

当前实现已经具备重要安全基础：

- sqlglot 按方言解析，无法证明只读时 fail-closed；
- 识别堆叠语句、写操作、DDL、权限操作和 MySQL 可执行注释；
- 演示图拒绝写操作，私有图写操作需要显式确认；
- 自动 Healing 不允许执行破坏性 SQL；
- 数据库执行有超时和结果行数限制。

但上述能力回答的是“能否安全尝试执行”，没有完整回答“SQL 是否符合用户语义”。典型风险包括：

- 要求按客户统计，SQL 却按订单行输出；
- 要求各月最后一次状态，SQL 使用普通聚合丢失对应列；
- 窗口函数缺少 PARTITION BY 或使用错误排序；
- Join 扩大行数后直接 SUM，导致重复计数；
- Healing 为修复列名错误而重写了 Join 或过滤条件；
- 查询可执行但漏掉用户明确要求的排除条件；
- 在大 Schema 中反复切换 SQL 骨架，没有稳定锚点。

## 2. 设计目标

1. 在 SQL 执行之前产出稳定、可测试的 `SqlInspection`。
2. 将安全、复杂度、结构和可确定检查的语义规则分层。
3. 支持 `observe` 与 `enforce` 两种模式，先观测再阻断。
4. 让策略拒绝回到受约束修复，而不是直接进入数据库错误 Healing。
5. 保存同一请求中的最佳 SQL 和骨架，在后期收敛而非继续发散。
6. 所有规则按方言运行，并保持现有破坏性确认行为。

## 3. 处理位置

```text
AnalysisAgent
  │  initial_sql
  ▼
Dialect normalization / identifier quoting
  ▼
SqlInspector ──► SqlInspection
  ▼
SqlPolicyGate
  ├─ allow ───────────────► SqlRunner
  ├─ require_confirmation ► 现有确认流程
  ├─ repair ──────────────► GovernanceRepairAgent ──► 重新检查
  └─ reject ──────────────► 稳定错误/追问

数据库执行错误 ───────────► 现有 HealerAgent ──► 重新检查 ──► SqlRunner
```

任何由 RepairAgent 或 HealerAgent 产生的新 SQL 都必须重新经过完整 PolicyGate。

## 4. 数据模型

```python
class SqlFeatureSet(BaseModel):
    statement_count: int
    root_type: str
    tables: list[str]
    columns: list[str]
    join_count: int
    join_types: list[str]
    cte_count: int
    max_subquery_depth: int
    aggregate_functions: list[str]
    group_by_expressions: list[str]
    order_by_expressions: list[str]
    window_functions: list[str]
    has_partition_by: bool
    has_window_order_by: bool
    has_distinct: bool
    has_limit: bool
    predicates: list[str]


class SqlIntentProfile(BaseModel):
    requested_grain: str | None
    grouping_dimensions: list[str]
    metrics: list[str]
    filters: list[str]
    ordering: list[str]
    limit: int | None
    requires_ranking: bool = False
    requires_navigation_window: bool = False
    ambiguity_flags: list[str] = []


class PolicyViolation(BaseModel):
    rule_id: str
    category: Literal["safety", "complexity", "schema", "semantic", "policy"]
    severity: Literal["info", "warning", "error", "critical"]
    message_for_model: str
    message_for_user: str | None = None
    repairable: bool = False
    evidence: dict[str, Any] = {}


class SqlInspection(BaseModel):
    dialect: str
    parsed: bool
    canonical_sql: str | None
    signature: str | None
    core_signature: str | None
    features: SqlFeatureSet | None
    violations: list[PolicyViolation]
```

`evidence` 只保存表名、规则和表达式摘要，不保存结果数据。

## 5. 规则分层

### 5.1 L0 解析与语句边界

- SQL 非空；
- 仅允许配置数量的语句，默认一条；
- 按目标数据库方言解析；
- 无法解析时不执行；
- 保留现有 MySQL 可执行注释和未知命令 fail-closed 行为。

### 5.2 L1 安全规则

- 复用现有 `detect_destructive_operation()`；
- 自动修复路径不得产生破坏性语句；
- 演示图始终只读；
- 私有图写操作沿用确认流程；
- 可配置阻止调用未知函数、外部文件、网络或过程语言入口；
- 数据库只读账号和事务设置仍是最终边界。

### 5.3 L2 复杂度规则

建议初始策略：

| 规则 | 默认值 | 行为 |
|---|---:|---|
| SQL 最大字符数 | 10000 | 超出拒绝 |
| Join 最大数量 | 15 | 超出拒绝或要求简化 |
| 子查询最大深度 | 5 | 超出拒绝 |
| CTE 最大数量 | 8 | 超出警告/拒绝 |
| 返回行数 | 继续使用 `QUERY_MAX_ROWS` | 由 SqlRunner 物理限制 |
| 笛卡尔积 | 0 | 无显式允许时拒绝 |

阈值必须可配置且进入 Trace，不能只写在 Prompt 中。

### 5.4 L3 Schema 一致性

- 引用表应存在于召回/补充 Schema 或允许的系统表集合；
- 引用列应能解析到明确表；
- 别名引用必须有定义；
- Join 字段优先验证是否存在关系或类型兼容；
- 对无法可靠验证的方言特性输出 warning，不得伪造确定结论。

Schema 规则失败可触发一次定向重探索，而不是直接要求模型盲改列名。

### 5.5 L4 语义形态

可确定检查的规则包括：

- 请求“按 X 统计”时，输出粒度与 GROUP BY 是否覆盖 X；
- 使用聚合时非聚合投影是否符合方言规则；
- 请求排名时是否存在排序依据，窗口是否按期望维度分区；
- LAG/LEAD/FIRST_VALUE/LAST_VALUE 是否有窗口排序；
- 请求 Top N 时是否存在 ORDER BY 和 LIMIT；
- 明确要求去重时是否使用合理的 DISTINCT 或先聚合；
- Join 后聚合是否存在明显重复计数风险；
- 明确的状态、时间和排除条件是否体现在谓词中。

自然语言意图无法确定时应标记 ambiguity，优先追问，不应让规则猜测业务口径。

### 5.6 L5 部署策略

部署方可以定义：

- 禁止访问的 schema/table/column；
- 强制时间范围或最大扫描窗口；
- 特定用户组允许的操作；
- 必须通过数据库原生 RLS 的数据源；
- 是否允许系统表和元数据查询。

该层属于策略接口，不在第一阶段实现字符串拼接式 RLS。

## 6. 治理状态与 SQL 锚点

```python
@dataclass(slots=True)
class SqlGovernanceState:
    request_id: str
    intent_profile: SqlIntentProfile | None = None
    attempts: int = 0
    policy_rejections: int = 0
    execution_failures: int = 0
    last_sql: str | None = None
    last_signature: str | None = None
    last_violations: list[str] = field(default_factory=list)
    best_sql: str | None = None
    best_signature: str | None = None
    best_violation_count: int | None = None
    best_support_count: int = 0
    frozen: bool = False
    freeze_reason: str | None = None
```

### 6.1 最佳 SQL

SQL 通过安全和 Schema 规则、执行成功且语义违规更少时，可以成为 best SQL。相同 core signature 多次成功会增加 support count。

### 6.2 Skeleton Freeze

满足以下条件时可冻结 SQL 骨架：

- 已至少有一个执行成功的候选；
- 行粒度与核心 Join 被判断为合理；
- 相同 core signature 获得至少两次支持，或进入尝试预算后段；
- 当前剩余问题属于列名、函数方言、格式或局部谓词错误。

冻结后允许修改：标识符、方言函数、明确错误的局部表达式、缺失过滤。禁止无证据地替换主表、删除关键 Join、改变 GROUP BY 粒度或移除用户过滤。

## 7. 修复路径

### 7.1 Governance Repair

处理策略违规，不执行数据库：

- 输入：问题、有限 Schema、当前 SQL、PolicyViolation、best SQL 和冻结约束；
- 输出：一条 SQL 和逐条违规的修复说明；
- 每次修复后重新解析、重新检查；
- 默认最多两次，超过预算转为追问或明确拒绝。

### 7.2 Execution Healing

继续由 HealerAgent 处理数据库错误，但补充约束：

- 将数据库错误分类为列/表不存在、类型、语法、权限、超时、资源、连接等；
- 权限、超时、连接错误不应盲目重写 SQL；
- 每个 healed SQL 重新经过 SqlPolicyGate；
- 若骨架冻结，Healer 只能做允许的局部修复；
- Trace 同时保留 initial SQL、healed SQL 的签名和差异摘要。

## 8. 配置草案

```text
SQL_GOVERNANCE_ENABLED=false
SQL_GOVERNANCE_MODE=observe          # observe | enforce
SQL_GOVERNANCE_MAX_QUERY_LENGTH=10000
SQL_GOVERNANCE_MAX_JOINS=15
SQL_GOVERNANCE_MAX_SUBQUERY_DEPTH=5
SQL_GOVERNANCE_MAX_CTES=8
SQL_GOVERNANCE_MAX_REPAIR_ATTEMPTS=2
SQL_GOVERNANCE_FREEZE_ENABLED=true
SQL_GOVERNANCE_FREEZE_MIN_SUPPORT=2
SQL_GOVERNANCE_LOG_SQL_TEXT=false
```

配置加载时应进行范围校验并 fail-fast。

## 9. 新事件与兼容

建议新增可选流事件：

```json
{"type":"sql_governance","mode":"observe","decision":"repair","attempt":1,"violations":[{"rule_id":"semantic.window_order_required","severity":"error"}],"final_response":false}
```

旧客户端遇到未知事件应忽略；既有 `sql_query`、`destructive_confirmation`、`healing_*` 和最终结果字段不变。治理详情不应包含完整 Prompt 或数据库结果。

## 10. 测试矩阵

| 维度 | 必测案例 |
|---|---|
| 方言 | PostgreSQL/MySQL/Snowflake 的引号、日期、LIMIT、窗口语法 |
| 安全 | 写语句、数据修改 CTE、堆叠语句、CALL、未知命令、可执行注释 |
| 复杂度 | Join/CTE/子查询边界值、笛卡尔积 |
| Schema | 未知表、未知列、别名冲突、关系缺失 |
| 聚合 | 错误粒度、重复计数、DISTINCT、非聚合列 |
| 窗口 | 缺少分区、缺少排序、排名和导航函数 |
| 修复 | 策略修复后仍需重新检查；Healing 不得绕过确认 |
| 冻结 | 局部修复允许，改变主表/Join/粒度被拒绝 |
| 降级 | sqlglot 不支持的语法按模式 warning 或拒绝，不崩溃 |

## 11. 上线步骤

1. 只实现 Inspector 和结构化 Trace，不改变行为。
2. `observe` 模式运行评测数据集和受控流量，统计规则命中与误报。
3. 先 enforce L0/L1 安全和明确复杂度规则。
4. 在有回归用例的前提下逐步启用 Schema 与语义规则。
5. 引入 Governance Repair，再引入 skeleton freeze。
6. 每条规则单独提供开关和命中指标，出现误报可局部回滚。

## 12. 完成定义

- 每次 SQL 执行前都有 SqlInspection；
- 任何 Repair/Healing 结果都会重新治理；
- observe/enforce 两种模式有相同 Trace；
- 现有写操作确认和演示图只读测试全部保持通过；
- 评测报告能区分策略拒绝、执行失败和语义错误；
- 核心数据集准确率不低于基线；
- 治理规则、阈值和版本写入 Trace；
- 日志默认不记录完整 SQL 文本和敏感结果。
