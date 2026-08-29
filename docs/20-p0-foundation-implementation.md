# P0 Foundation 落地说明

本文记录 QueryWeaver-NG 当前已经落地的第一批 P0 后端基础设施。它是实现说明和使用入口，不把设计提案（13～19）描述成全部完成；代码与测试是最终行为依据。

## 1. 本轮已实现

当前代码形成了三块可以独立使用的基础能力：

| 能力 | 入口 | 当前定位 |
|---|---|---|
| 请求上下文与 Trace | `api/observability/`、`api/core/text2sql.py` | 为一次 `run_query()` / `run_confirmed()` 提供 request-scoped ContextVar、根 Trace、阶段计时、warnings 和 Provider 边界 |
| SQL Governance | `api/governance/`、`api/core/text2sql.py` | 在标识符规范化后、数据库执行前做 AST 检查和复杂度策略评估 |
| 离线评测骨架 | `api/evaluation/`、`evaluation/datasets/` | 提供 JSONL 数据契约、结果规范化/等价比较、事件摘要、注入式 Runner、报告比较和 CLI |

### 1.1 Context、Trace 与生命周期

`QueryExecutionContext` 保存 request_id、conversation_id（可选）、user_id、graph_id/namespaced graph、database_type、model、开始时间和安全 metadata。Trace 由 `PipelineTrace` 与 `StageTrace` 组成，Provider 接口支持 stage span/timing、事件和 metric；NoOp、logging/in-memory 实现均不会让查询依赖观测后端。

`run_query()` 与 `run_confirmed()` 现在是生命周期 wrapper，内部业务生成器由 wrapper 负责关闭。正常完成、业务异常、取消、调用方提前 `aclose()` 和早期校验异常都会：

1. 给根 Trace 写入 `success`、`error` 或 `cancelled`；
2. 关闭内部 async generator；
3. reset 当前任务的 ContextVar token；
4. 让后续同一 task 不继承上一个请求的上下文。

Trace/日志只允许安全摘要，不保存 API Key、密码、完整数据库连接串或完整结果集。`QueryMetadata` 和治理事件增加的字段均为可选字段，原有 QueryResult 平铺字段、SDK 调用方式、SSE 旧事件仍兼容。

### 1.2 SQL Governance

`SqlInspector` 基于 sqlglot 提取语句数、根类型、表、列、JOIN、CTE、子查询深度、聚合、GROUP BY、ORDER BY、窗口、DISTINCT、LIMIT，并计算稳定 `signature` / `core_signature`。`SqlGovernancePolicy` 支持 SQL 长度、JOIN、CTE、子查询深度和解析失败等阈值。

配置位于 `api/config.py`：

```text
SQL_GOVERNANCE_ENABLED=false
SQL_GOVERNANCE_MODE=observe
```

默认关闭时不改变旧 SSE 事件流，只保留内部安全 metadata/Trace；因此旧消费者不会看到新增 `sql_governance` 事件。启用后：

- `observe`：发出 `sql_governance` 摘要事件并记录违规，但不阻断原有流程；
- `enforce`：对 error/critical 违规返回稳定错误码并在数据库执行前拒绝；
- 生成 SQL、Healer 最终 SQL、confirmed SQL 均在执行前治理；Healer 不能绕过检查；
- 破坏性 SQL 仍复用既有 `detect_destructive_operation` 与确认流程。

本轮没有实现字符串/RLS 改写，也没有新增 LLM RepairAgent。

### 1.3 离线评测骨架

数据模型位于 `api/evaluation/models.py`，主要对象是：

- `SqlTestCase`：case id、数据库/图标识、方言、问题上下文、ground-truth SQL、标签和 `ExpectedOutcome`；
- `ExpectedOutcome`：`sql`、`followup`、`rejected`、`error` 契约，要求/禁止事件及复杂度、耗时和结果比较限制；
- `PipelineInvocation` / `PipelineInvocationRecord`：线上事件的安全 stage 摘要；
- `SqlExecutionArtifact`：列、行数、有限 preview、稳定 hash 和错误摘要；不保存无界结果；
- `EvaluationResult` / `EvaluationReport` / `ComparisonReport`：单 case、批次和 baseline/candidate 结果。

JSONL loader 会逐行校验、报告文件名与行号、拒绝重复 id，并支持 `case-id`、tag、dialect 过滤。数据集元数据可用第一行 `_dataset` 内联，也可以使用 `<file>.meta.json` sidecar。示例文件为 [smoke.example.jsonl](../evaluation/datasets/smoke.example.jsonl)，名称明确表示它是 example，不是实测 baseline。

结果规范化对 Decimal、float 容差、date/datetime/time、bytes、UUID 做确定性转换；无序比较使用多重集合语义，保留重复行，`NULL` 不等于空串。大结果只保留有限 preview、row_count 和 ordered/unordered hash。

事件适配器消费现有 `run_query` 事件和 `_Final(QueryResult)`，只输出 stage、状态、列名/行数、签名和耗时摘要，不复制 Text2SQL 管线，不记录 API Key、DB URL 或完整结果。

Runner 通过注入 `PipelineInvoker` 与 `SqlRunner` 工作，不创建模型客户端或数据库连接。SQL outcome 会使用同一个注入 runner 分别执行 ground-truth SQL 和 agent final SQL；默认只读并对多语句、解析失败、写 SQL fail-closed。单 case 失败不会终止整批，最大并发可配置。`OnlinePipelineInvoker` 只是现有 `run_query` 事件流的薄适配器。

## 2. CLI

CLI 入口：

```powershell
# 校验、过滤并打印数据集摘要
python -m api.evaluation.cli validate evaluation/datasets/smoke.example.jsonl --tag smoke

# 不调用模型/数据库，生成显式指定的临时报告
python -m api.evaluation.cli run evaluation/datasets/smoke.example.jsonl --dry-run --output <tmp>\smoke.json

# 比较两个已经生成的报告；发现回退时返回 1
python -m api.evaluation.cli compare baseline.json candidate.json --fail-on-regression
```

`run` 在非 dry-run 模式下没有内置 profile resolver，会明确报错并要求应用代码注入 `EvaluationRunner`；不会偷偷读取环境凭据或连接真实数据库。报告输出路径必须由调用方显式给出，写入采用同目录临时文件加原子替换。

Python 注入示例：

```python
from api.evaluation import EvaluationDatasetLoader, EvaluationRunner

dataset = EvaluationDatasetLoader().load("cases.jsonl")
runner = EvaluationRunner(pipeline_invoker, read_only_sql_runner, max_concurrency=4)
report = await runner.run(dataset)
```

## 3. 兼容、隐私与回滚

- 默认治理关闭；默认查询行为、旧 SSE 事件、QueryResult 平铺字段和 SDK 签名保持兼容。
- 新增 Trace、治理、评测字段都是可选或摘要字段；旧消费者可以忽略 `sql_governance`。
- 报告和错误文本对 password、api key、token、secret、authorization、DSN/URL 做 key/value 和 URL 脱敏，并限制字符串、列表、映射和嵌套深度。
- Query result 不以完整 JSON 进入 Trace/Report；仅保存有限 preview、行数和稳定 hash。
- 回滚时可将 `SQL_GOVERNANCE_ENABLED=false`，停止使用 `api.evaluation` CLI/Runner，并回退部署本轮新增的 `api/observability`、`api/governance`、`api/evaluation` 文件；不需要数据迁移。若只回滚治理，保留 Context/Trace 不影响旧查询路径。

## 4. 验证结果

本轮新增评测测试：

```powershell
.venv\Scripts\python.exe -m pytest -q `
  tests\unit\test_evaluation_dataset.py `
  tests\unit\test_evaluation_runner.py `
  tests\unit\test_evaluation_compare.py `
  tests\unit\test_evaluation_cli.py `
  tests\unit\test_evaluation_normalize.py `
  tests\unit\test_evaluation_trace_adapter.py
```

结果：`29 passed`。根侧已复核第一批 P0 基础测试为 `123 passed`；最终全量 pytest 为 `178 passed, 1 warning`。

另外已验证：

- `validate smoke.example.jsonl` 成功，四个 case 均可加载；
- `run --dry-run` 可写入系统临时目录，且不在仓库留下报告；
- `from api.evaluation import EvaluationRunner, compare_reports, write_report` 导入成功。

## 5. 明确未实现与后续

本轮不是完整评测平台，也不意味着 docs 13～19 全部完成。尚未实现：

- 真实数据库 fixture/profile resolver、真实 baseline 指标和生产质量门禁；
- CI 回归门禁接入、LLM Judge/语义评分；
- 强一致审计存储、OTel exporter、长期保留/采样策略；
- Pipeline V2 的完整 Stage/能力接口拆分与迁移；
- WP5 及之后的状态、Artifact、会话/记忆持久化、RLS 等存储能力；
- 复杂 SQL 自动改写、权限策略改写和新的 RepairAgent。

后续应先补受控 fixture/profile 与 CI dry-run/回归门禁，再评估 OTel、审计存储和 Pipeline V2 的渐进迁移。
