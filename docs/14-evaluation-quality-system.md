# 14 Text2SQL 评测与质量门禁

> 状态：设计提案。目标是在不依赖人工逐条查看 SQL 的情况下，持续比较模型、Prompt、Schema 检索、治理和 Healing 对答案质量的影响。

## 1. 目标

评测系统必须回答以下问题：

1. 生成 SQL 是否可以安全执行？
2. 执行结果是否与标准答案等价？
3. 是否选对表、字段、Join、过滤、聚合粒度和排序？
4. Schema 初始召回是否足够，重探索是否带来真实增益？
5. Healing 修复的是执行错误，还是无意中改变了业务语义？
6. 新模型、Prompt 或配置相对基线提升了哪些类型问题，又退化了哪些类型问题？
7. 性能、Token、模型请求数和失败率是否在可接受范围内？

## 2. 边界

### 2.1 包含

- 单轮和多轮自然语言问题；
- PostgreSQL、MySQL、Snowflake 方言；
- 标准 SQL 与标准结果；
- 结果集等价、列和顺序约束、期望失败、期望追问；
- Schema 检索、重探索、治理、Healing 和最终响应 Trace；
- 版本化报告、基线比较和 CI 门禁。

### 2.2 不包含

- 在生产数据库上运行写 SQL；
- 使用线上用户数据构建未脱敏数据集；
- 仅依赖 SQL 文本相等判断正确性；
- 让 LLM Judge 成为唯一裁判；
- 为评测复制一套与线上不同的 Text2SQL 实现。

## 3. 核心模型

```python
class ExpectedOutcome(BaseModel):
    kind: Literal["sql", "followup", "rejected", "error"] = "sql"
    required_event_types: list[str] = []
    forbidden_event_types: list[str] = []
    max_replanning_rounds: int | None = None
    max_healing_attempts: int | None = None
    max_execution_time_ms: int | None = None
    order_sensitive: bool = False


class SqlTestCase(BaseModel):
    id: str
    database_id: str
    graph_id: str
    dialect: Literal["postgresql", "mysql", "snowflake"]
    question: str
    chat_history: list[str] = []
    result_history: list[str] = []
    instructions: str | None = None
    ground_truth_sql: str | None = None
    expected_columns: list[str] = []
    expected_outcome: ExpectedOutcome = ExpectedOutcome()
    tags: list[str] = []
    difficulty: Literal["easy", "medium", "hard"] | None = None
    metadata: dict[str, Any] = {}


class PipelineInvocationRecord(BaseModel):
    stage: str
    status: str
    started_at: datetime
    duration_ms: float
    input_summary: dict[str, Any] = {}
    output_summary: dict[str, Any] = {}
    error_code: str | None = None


class EvaluationResult(BaseModel):
    test_case_id: str
    passed: bool
    score: float
    issue_tags: list[str]
    agent_sql: str | None
    final_sql: str | None
    ground_truth_artifact: SqlExecutionArtifact | None
    agent_artifact: SqlExecutionArtifact | None
    trace: list[PipelineInvocationRecord]
    metrics: dict[str, float]
```

`database_id` 是评测运行时标识，不应包含密码；真实连接通过本地注册表或 CI Secret 映射。

## 4. 数据集格式

建议使用 JSONL：每行一个测试用例，便于增量维护、筛选和并行执行。

```json
{"id":"sales-001","database_id":"sales-fixture","graph_id":"sales","dialect":"postgresql","question":"按月份统计今年已支付订单金额","ground_truth_sql":"SELECT date_trunc('month', paid_at) AS month, SUM(amount) AS amount FROM orders WHERE status = 'paid' AND paid_at >= date_trunc('year', CURRENT_DATE) GROUP BY 1 ORDER BY 1","expected_columns":["month","amount"],"expected_outcome":{"kind":"sql","order_sensitive":true,"max_replanning_rounds":1},"tags":["aggregation","time-filter","order-by"],"difficulty":"medium"}
```

数据集至少分四层：

| 层级 | 内容 | 用途 |
|---|---|---|
| smoke | 20～50 条核心路径 | 每个 PR 快速运行 |
| core | 主要业务问题和 SQL 结构 | 合并门禁 |
| regression | 历史线上缺陷与修复案例 | 防止问题复发 |
| stress | 大 Schema、歧义、多轮、超时和供应商异常 | 定时或发布前运行 |

每个真实缺陷修复必须先添加失败用例，再修改代码。

## 5. 运行时设计

```text
EvaluationDataset
      │
      ▼
EvaluationRuntimeResolver ──► 隔离数据库 / graph / Stores / 模型配置
      │
      ▼
EvaluationRunner（并发受限）
      │
      ├─ 调用与线上相同的 PipelineOrchestrator
      ├─ 收集 PipelineEvent 与 PipelineTrace
      ├─ 执行 ground-truth SQL
      ├─ 执行最终 agent SQL（只读事务）
      └─ 运行确定性 evaluator，必要时再运行 LLM Judge
      │
      ▼
EvaluationReport / ComparisonReport / JSON artifacts
```

SQL 用例同时报告两个正交指标：

- `text2sql_execution_accuracy`：只判断最终 SQL 与 ground-truth SQL 的执行结果是否等价；即使后续 Response Formatter 失败，只要 SQL 已产生，仍继续判分。
- `pipeline_end_to_end_success_rate`：保留完整链路口径，Response Formatter、事件契约、SQL 语义等任一环节失败都会计入失败。旧有 `passed/pass_rate` 保持兼容，仍表示完整评测契约。

### 5.1 隔离原则

- 每个测试用例使用独立 `conversation_id` 和 `request_id`。
- 默认关闭写 SQL；即使测试标记允许，也只能对一次性数据库或事务回滚环境执行。
- 模型和 embedding 并发分别限流，避免供应商排队导致误判。
- 数据库 fixture 必须版本化；报告记录 fixture 版本或结构哈希。
- 对时间敏感 SQL 固定评测时钟，或在用例元数据中声明允许的时间窗口。

## 6. Trace 与现有事件映射

> 相关代码：`api/core/text2sql.py:279-739`、`api/core/result_models.py:11-97`。

评测系统不能只看最终 `QueryResult`，需要记录中间决策。现有流事件可以作为迁移起点：

| 现有事件 | Trace 信息 |
|---|---|
| `reasoning_step` | 阶段开始/结束；后续应以稳定 stage 字段替代解析 message |
| `schema_reexploration` | 轮次、新增表、累计表数、描述签名 |
| `sql_query` | 初始 SQL、置信度、缺失信息、歧义 |
| `destructive_confirmation` | 治理结果、操作类型、是否要求确认 |
| `healing_success/failed` | 初始错误、尝试数、最终 SQL 签名 |
| `query_result` | 行数、列名、截断状态，不把完整结果写入通用日志 |
| `ai_response` | 最终回答摘要和长度 |
| `error` | 稳定 error_code、stage、可重试性 |

在 Pipeline V2 中，评测直接消费结构化 Trace；旧流程过渡期可由事件适配器生成 Trace。

## 7. Evaluator 设计

### 7.1 基础有效性

- 是否生成单条 SQL；
- sqlglot 是否可按目标方言解析；
- 是否被现有破坏性检测判为只读；
- 是否成功执行；
- 是否超时、截断或触发行数上限。

### 7.2 结果等价

结果等价优先于 SQL 文本等价：

1. 统一列名大小写和驱动返回类型；
2. Decimal、整数、浮点按配置容差比较；
3. 日期时间统一时区和精度；
4. `order_sensitive=false` 时按规范化行排序后比较；
5. NULL 与空字符串不得默认视为等价；
6. 同名重复列必须保留位置，不能只转成普通 dict 后丢失；
7. 结果过大时比较总行数、稳定哈希和有限预览，而不是完整载入内存。

### 7.3 SQL 形态与语义标签

即使结果在小 fixture 上偶然相同，也应检查：

- 引用表和列；
- Join 数量和类型；
- 聚合函数、GROUP BY、DISTINCT；
- ORDER BY、LIMIT；
- 窗口函数、PARTITION BY、窗口排序；
- CTE 和子查询层数；
- 时间、状态、租户等关键过滤条件。

形态差异用于生成 issue tag，不应一律直接判失败。最终策略由用例标签决定。

### 7.4 行为契约

对于 Schema 不足或问题歧义的用例，正确结果可能是追问而不是 SQL。应支持：

- 必须出现 `followup_questions`；
- 不得出现 `query_result`；
- 重探索不超过指定轮数；
- Schema 无新增表时必须停止；
- Healing 不得用于策略拒绝或破坏性 SQL。

### 7.5 LLM Judge

LLM Judge 仅用于确定性检查难以覆盖的场景，例如回答解释是否与结果一致、两个结果预览是否业务等价。要求：

- 输入包含问题、标准 SQL、双方执行摘要、SQL 特征和 Trace 摘要；
- 使用结构化输出并记录 judge 模型和 Prompt 版本；
- Judge 失败不能覆盖确定性失败，也不能让明显执行错误通过；
- 报告分别展示 deterministic score 与 judge score；
- 核心门禁必须能在关闭 Judge 时运行。

## 8. 报告与比较

报告至少包含：

- 总通过率、平均分、P50/P95 延迟；
- 按数据库、难度、标签、模型、Prompt 版本分类；
- Schema 初始命中率、重探索触发率和有效新增表比例；
- Healing 触发率、成功率及语义回退率；
- Token、模型请求数、embedding 请求数；
- issue tag 分布；
- 相对基线新增通过、由通过变失败、性能显著回退的用例列表。

比较报告必须输出机器可读 JSON；Markdown/HTML 只作为展示层。当前评测报告同时支持：

- JSON 作为完整、可供程序比较和后续统计的事实源；
- Markdown 作为面向人的摘要，展示总体指标、运行配置、问题分布、逐题结果和失败详情；
- JSON 逐题结果保留 easy/medium/hard 难度，并输出机器可读的 `difficulty_breakdown`；
- Markdown 逐题表标明难度，并用“难度 × 最终通过状态”列联表展示各档通过/不通过题数、档内占比和样本占比；
- Markdown 生成沿用 JSON 报告的统一脱敏规则，不输出凭据、内部连接地址或未列入安全白名单的 Provider 原始错误；
- BIRD MySQL 脚本在写出 `report.json` 后自动生成同目录的 `report.md`，也可通过 `--markdown-report` 指定路径。

## 9. CLI 草案

```text
python -m api.evaluation.cli run \
  --dataset evaluation/datasets/smoke.jsonl \
  --profile local-postgres \
  --output evaluation_results/current

python -m api.evaluation.cli compare \
  --baseline evaluation_results/baseline/report.json \
  --candidate evaluation_results/current/report.json \
  --fail-on-regression

python -m api.evaluation.cli render \
  evaluation_results/current/report.json

python evaluation/run_bird_mysql.py \
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl \
  --report evaluation_results/current/report.json
```

### BIRD Mini-Dev 50 题难度分层集

`evaluation/generate_bird_inputs.py` 除 full 和 smoke-11 外，还会生成可复现的
50 题分层集。抽样使用源数据难度占比和最大余数法；当前 500 题 Mini-Dev 的
50 题配额为 easy 15、medium 25、hard 10。默认 `seed=42`，保留原 smoke-11
全部题目、覆盖全部 11 个数据库，并在最后打乱执行顺序，避免难度与运行时段相关。

PowerShell 生成命令：

```powershell
.\.venv\Scripts\python.exe evaluation\generate_bird_inputs.py `
  --source "D:\PycharmProjects\data_analyze_agent\minidev_0703\minidev\MINIDEV\mini_dev_mysql.json" `
  --output-dir evaluation\datasets `
  --stratified-size 50 `
  --seed 42
```

生成文件：
`evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl`。
不同模型之间应保持 `--seed` 和该 JSONL 不变，确保比较的是同一批问题。

使用已登记评测图中的 MySQL 凭据运行：

```powershell
.\.venv\Scripts\python.exe evaluation\run_bird_mysql.py `
  --dataset evaluation\datasets\bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl `
  --report evaluation_results\bird_mini_dev_mysql_oracle-evidence_stratified_50\report.json `
  --credentials-from-graph `
  --max-concurrency 1
```

脚本会先执行全部 50 条 gold SQL 作为数据库预检，随后调用 Text2SQL，并自动在
JSON 报告旁生成同名 Markdown 报告。为保证不同模型延迟结果可比，建议固定
`--max-concurrency 1`。

`render` 默认把 `report.json` 转换为同目录的 `report.md`；使用 `--output <path>` 可指定其他 Markdown 路径。这个转换只读取已有 JSON，不连接数据库，也不会再次调用模型。
旧版 JSON 报告若尚未保存逐题难度，可额外传入
`--dataset <source.jsonl>`，按 case ID 补全难度后生成列联表；该操作同样不会运行模型或 SQL。

建议支持 `--case-id`、`--tag`、`--dialect`、`--max-concurrency`、`--resume` 和 `--no-judge`。

## 10. CI 质量门禁

| 门禁 | PR | 主分支/定时 | 发布前 |
|---|---:|---:|---:|
| smoke 数据集 | 必须 | 必须 | 必须 |
| core 数据集 | 可按变更路径触发 | 必须 | 必须 |
| regression 数据集 | 相关模块变更时 | 必须 | 必须 |
| 三方言 | 改动 loader/治理时 | 定时 | 必须 |
| LLM Judge | 可关闭 | 可选 | 建议 |
| stress | 否 | 定时 | 必须 |

建议初始门禁：零新增核心失败；总通过率不低于基线；P95 回退超过 10% 时提示并要求解释；任何安全测试失败直接阻断。

## 11. 测试策略

- 单元测试：数据集解析、结果规范化、容差、排序、哈希、issue tag。
- 契约测试：三个 SqlRunner 对相同 fixture 返回统一 `SqlExecutionArtifact`。
- 集成测试：真实 Orchestrator + 假模型 + 测试 Stores。
- 故障测试：模型超时、embedding 超时、数据库超时、Judge 解析失败和 Trace 保存失败。
- 隐私测试：报告中不得出现密钥、密码、完整连接串和未声明的结果字段。
- 可重复性测试：相同 fixture、确定性假模型和固定时钟应生成相同报告。

## 12. 分阶段落地

1. 建立数据模型、JSONL loader 和结果等价 evaluator。
2. 用事件适配器从现有 `run_query()` 抽取 Trace。
3. 建立 20～50 条 smoke 数据集并生成首个基线。
4. 增加 ComparisonReport 和 CI 非阻断报告。
5. 将历史缺陷逐步加入 regression 数据集。
6. Pipeline V2 上线后改为直接消费结构化 Trace。
7. 基线稳定后启用阻断式质量门禁。

## 13. 完成定义

- smoke/core/regression 三类数据集有版本和维护人；
- 可以选择模型、Prompt 和配置运行同一数据集；
- 标准 SQL 与生成 SQL均在隔离只读环境执行；
- 报告能定位到失败阶段和 issue tag；
- 能比较基线与候选并输出新增回退；
- CI 可以按阈值阻断；
- 评测与线上使用相同 Orchestrator、Policy 和 SqlRunner；
- 评测产物通过隐私检查。
