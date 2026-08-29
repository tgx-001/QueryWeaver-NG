# QueryWeaver-NG 评测入口与流程

本文说明 QueryWeaver-NG 的 BIRD Mini-Dev MySQL 评测入口、数据准备、运行方式、报告产物和回归比较流程。

## 1. 评测入口总览

| 目的 | 入口 | 是否真实调用模型/数据库 |
|---|---|---|
| 生成 BIRD JSONL 输入 | `evaluation/generate_bird_inputs.py` | 否 |
| 校验 JSONL 数据集 | `python -m api.evaluation.cli validate` | 否 |
| 运行真实 BIRD MySQL 评测 | `evaluation/run_bird_mysql.py` | 是：QueryWeaver、MySQL、Schema 图/向量存储 |
| 将 JSON 报告渲染为 Markdown | `python -m api.evaluation.cli render` | 否 |
| 比较基线与候选报告 | `python -m api.evaluation.cli compare` | 否 |
| 运行代码回归测试 | `python -m pytest tests -q` | 否，集成测试按 fixture/环境决定 |

注意：`python -m api.evaluation.cli run` 目前只提供通用评测器的 `--dry-run` 入口；它没有内置应用 Profile Resolver，不能替代真实 BIRD 评测。真实 BIRD 评测使用 `evaluation/run_bird_mysql.py`。

以下命令均假设当前目录是项目根目录：

```powershell
Set-Location 'D:\PycharmProjects\data_analyze_agent\QueryWeaver-NG'
$py = '.\.venv\Scripts\python.exe'
```

## 2. 测试前置条件

1. BIRD Mini-Dev MySQL 原始文件已经下载到本地，例如 `mini_dev_mysql.json`。
2. BIRD 数据库已经导入评测 MySQL 实例；脚本默认使用 `127.0.0.1:3307`、用户 `bird_eval`。
3. QueryWeaver 的 Neo4j/Chroma Schema 已为评测数据库建立，且每道题的 `graph_id` 能映射到对应 Schema。
4. 项目的 `.env` 已配置 LLM、Embedding、Neo4j、Chroma 和 Pipeline 开关。
5. 首次运行建议 `--max-concurrency 1`；确认连接和模型稳定后再提高并发。

密码不要写入命令行历史或报告文件，推荐临时设置：

```powershell
$env:BIRD_MYSQL_PASSWORD = '<your-bird-eval-password>'
```

也可以让脚本从第一个评测图的数据库 URL 读取地址和凭据：

```powershell
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/smoke_11/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/smoke_11/report.md `
  --credentials-from-graph `
  --max-concurrency 1
```

使用 `--credentials-from-graph` 时，第一个 case 对应的 `evaluation_<graph_id>` 图中必须保存完整 MySQL URL。生产环境更推荐显式的评测账号和端口。

## 3. 生成评测输入

`generate_bird_inputs.py` 会生成全量、每数据库一题的 Smoke、按难度分层抽样三类 JSONL。默认分层样本为 50 题，并强制包含 Smoke 题。

```powershell
& $py evaluation/generate_bird_inputs.py `
  --source 'D:\PycharmProjects\data_analyze_agent\minidev_0703\mini_dev_mysql.json' `
  --output-dir evaluation/datasets `
  --stratified-size 50 `
  --seed 42
```

原始文件名不同只需替换 `--source`。`--no-evidence` 生成不注入 BIRD 外部知识的对照组；`--no-database-coverage` 关闭每个数据库至少抽到一题的约束。

默认输出：

```text
evaluation/datasets/bird_mini_dev_mysql_oracle-evidence.jsonl
evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl
evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl
```

脚本会打印全量 case 数、数据库数、分层难度计数和 Smoke case 列表；这段输出应与报告一起保存。

## 4. 校验数据集

真实运行前先校验 JSONL：

```powershell
& $py -m api.evaluation.cli validate `
  evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --dialect mysql

& $py -m api.evaluation.cli validate `
  evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl `
  --dialect mysql
```

重点检查 `case_count`、`skipped_cases`、数据库覆盖、`ground_truth_sql`、`graph_id` 和 `dialect=mysql`。

## 5. 运行真实 BIRD MySQL 评测

### 5.1 Smoke 11

Smoke 评测用于快速确认 11 个数据库、Schema 映射、MySQL 连接和模型调用均正常：

```powershell
$env:BIRD_MYSQL_PASSWORD = '<your-bird-eval-password>'
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/oracle-evidence_smoke_11/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/oracle-evidence_smoke_11/report.md `
  --host 127.0.0.1 `
  --port 3307 `
  --user bird_eval `
  --max-concurrency 1
```

脚本先执行每道题的 Gold SQL preflight。只有全部 preflight 成功后才会调用模型，避免数据库导入错误浪费模型请求。

### 5.2 难度分层 50 题

```powershell
$env:BIRD_MYSQL_PASSWORD = '<your-bird-eval-password>'
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/oracle-evidence_stratified_50/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/oracle-evidence_stratified_50/report.md `
  --host 127.0.0.1 `
  --port 3307 `
  --user bird_eval `
  --max-concurrency 1
```

确认单题稳定后，可逐步提高并发，例如 `--max-concurrency 2` 或 `4`。并发升高会同时增加 LLM、Embedding、Neo4j 和 MySQL 压力，不能只看总耗时，还要检查 P95、超时和错误数。

### 5.3 全量数据集

```powershell
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/oracle-evidence_full/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/oracle-evidence_full/report.md `
  --max-concurrency 1
```

脚本也支持环境变量 `BIRD_MYSQL_HOST`、`BIRD_MYSQL_PORT`、`BIRD_MYSQL_USER` 和 `BIRD_MYSQL_PASSWORD`；命令行参数优先级更高。

## 6. 每次评测的执行流程

```text
原始 BIRD JSON
    ↓
generate_bird_inputs.py
    ↓
JSONL 数据集 + Smoke/分层抽样
    ↓
api.evaluation.cli validate
    ↓
run_bird_mysql.py
    ├─ 加载 JSONL
    ├─ 解析 MySQL 连接配置
    ├─ Gold SQL preflight
    ├─ OnlinePipelineInvoker 调用 QueryWeaver
    │   ├─ Legacy 或 Pipeline V2
    │   ├─ Schema/Prompt/Semantic/Governance/Healer
    │   └─ 收集安全事件和阶段耗时
    ├─ 执行生成 SQL
    ├─ 与 Gold 结果做等价性比较
    ├─ 汇总通过、失败、错误、follow-up 和延迟
    └─ 写出 JSON + Markdown
```

单题判定不是字符串比较 Gold SQL，而是：

1. Gold SQL 在评测 MySQL 上执行并保存期望结果；
2. QueryWeaver 生成 SQL 并实际执行；
3. 评测器比较两边结果的列、行、顺序和数值容差；
4. 同时保留 SQL、事件、错误码、阶段耗时和配置摘要用于诊断。

因此“生成了 SQL”不等于“通过”，`语义错误`、`行数不匹配`、`列不匹配`、`执行错误` 和 `unexpected follow-up` 应分别统计。

### 6.1 Text2SQL-only 口径

如果本轮只验证“是否生成并执行了正确 SQL”，可显式传入
`--evaluation-mode sql_only`。该模式仍执行 Gold SQL 与 Agent SQL 的结果等价性比较，
但不把 Response Formatter、用户友好回复、follow-up 或其他 SQL 生成后的管线告警计入
Text2SQL 通过率；报告中的端到端成功率显示为“未测量”。不传该参数时保持
`end_to_end` 默认行为不变：

```powershell
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/sql_only_smoke_11/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/sql_only_smoke_11/report.md `
  --evaluation-mode sql_only `
  --max-concurrency 1
```

通用离线 CLI 的 dry-run 也支持同一字段，便于验证报告元数据：

```powershell
& $py -m api.evaluation.cli run evaluation/datasets/smoke.example.jsonl `
  --dry-run --evaluation-mode sql_only `
  --output evaluation_results/smoke-sql-only.json
```

## 7. Pipeline 配置对照

新能力全部采用灰度开关。为保证 A/B 可解释，每次只改变一组开关，并保持模型、数据集、数据库快照、并发和随机种子一致。

### 7.1 Legacy 基线

```dotenv
PIPELINE_V2_ENABLED=false
PIPELINE_CONTEXT_FANOUT_ENABLED=false
SEMANTIC_LAYER_ENABLED=false
SEMANTIC_REPAIR_ENABLED=false
SCHEMA_RETRIEVAL_V2_ENABLED=false
PROMPT_ANALYSIS_VERSION=analysis-v1
ROLE_BASED_MODELS_ENABLED=false
STAGE_RETRY_POLICIES_ENABLED=false
```

### 7.2 推荐的改进链路对照组

```dotenv
PIPELINE_V2_ENABLED=true
PIPELINE_CONTEXT_FANOUT_ENABLED=true
SEMANTIC_LAYER_ENABLED=true
SEMANTIC_LAYER_MODE=observe
SEMANTIC_REPAIR_ENABLED=true
SCHEMA_RETRIEVAL_V2_ENABLED=true
PROMPT_ANALYSIS_VERSION=analysis-v2
ROLE_BASED_MODELS_ENABLED=true
STAGE_RETRY_POLICIES_ENABLED=true
```

其中 `SEMANTIC_LAYER_MODE=observe` 只记录语义违规，不直接拒绝 SQL；`SEMANTIC_REPAIR_ENABLED=true` 只对高置信、可修复的语义错误执行最多一次受约束修复。第一次评测建议先保持 `observe`，确认规则精度后再单独比较 `enforce`。

### 7.3 Analysis Best-effort SQL（Benchmark 可选恢复）

当需要评估“Analysis 响应格式失败或 schema 重探耗尽后仍能否产出只读 SQL”时，
可在当前进程的 `.env` 或命令行中显式开启：

```powershell
$env:ANALYSIS_BEST_EFFORT_SQL_ENABLED = "true"
```

该开关默认是 `false`，因此不会改变普通产品链路。开启后，系统会把已经召回且受字符预算约束的 schema 交给一个独立的、最多两次调用的结构化 SQL 恢复器；模型恢复失败时只在内存中判断是否可以构造真实 Schema 诊断探针，探针不会执行、不会交给 Governance/Healer，也绝不会成为最终 SQL。成功的模型恢复候选仍会经过 SQL auto-quote、Governance、数据库执行和 Healer，不能绕过拒绝规则；显式写请求、off-topic 请求或没有真实列的 schema 不会触发恢复。评测报告中的 `analysis_fallback` 事件只保留 `reason`、`method`、`attempts`、`sql_signature`、`best_effort_status`、`best_effort_failure_code` 和 `diagnostic_probe_available` 等安全摘要，不包含 SQL 原文。

建议为开启和关闭两组使用不同的报告目录，并保持模型、数据集、数据库快照及并发一致：

```powershell
$env:ANALYSIS_BEST_EFFORT_SQL_ENABLED = "true"
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/best_effort_smoke_11/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/best_effort_smoke_11/report.md `
  --max-concurrency 1
```

### 7.4 Schema 检索消融

| 组 | 关键开关 | 目的 |
|---|---|---|
| A | `SCHEMA_RETRIEVAL_V2_ENABLED=false` | 当前 Legacy 检索基线 |
| B | V2 开启、Neighbor fallback 关闭 | RRF/预算/Connector 的收益 |
| C | B + `SCHEMA_NEIGHBOR_FALLBACK_ENABLED=true` | 条件式 Neighbor 的边际收益 |
| D | C + 列/字符预算 | 上下文压缩与延迟收益 |

所有组使用相同数据集和 `--max-concurrency`，并记录实际生效配置。

## 8. 报告产物与阅读顺序

一次真实运行通常产生：

```text
report.json   # 机器可读的完整报告
report.md     # 人工阅读的汇总报告
```

推荐阅读顺序：

1. 总体通过率、端到端成功率和错误数；
2. 按难度、数据库和 issue tag 的聚合；
3. 各题的 `status`、`failure_reason`、生成 SQL/错误摘要；
4. 阶段耗时 P50/P95/Max、超时和重试；
5. Schema recall、注入表数、Neighbor/Connector 使用率；
6. 最后再打开原始 JSON 查看完整结构化字段。

如果已有 JSON 报告但没有 Markdown：

```powershell
& $py -m api.evaluation.cli render `
  evaluation_results/bird/mini_dev/mysql/oracle-evidence_stratified_50/report.json `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl `
  --output evaluation_results/bird/mini_dev/mysql/oracle-evidence_stratified_50/report.md
```

`--dataset` 会补充旧报告中可能缺失的难度字段，并重新生成按难度的通过/失败聚合。

## 9. 基线与候选比较

```powershell
& $py -m api.evaluation.cli compare `
  evaluation_results/bird/mini_dev/mysql/baseline/report.json `
  evaluation_results/bird/mini_dev/mysql/candidate/report.json `
  --output evaluation_results/bird/mini_dev/mysql/comparison.json `
  --fail-on-regression
```

退出码含义：

- `0`：没有检测到回退，或未启用回退门禁；
- `1`：检测到至少一个原本通过、候选变为失败的 case；
- `2`：参数、文件或数据格式错误。

比较报告会区分 `newly_passed`、`regressions`、`unchanged_passed`、`unchanged_failed`、新增题和移除题。只有相同 case ID、相同数据快照、相同数据库和相同评测口径的报告才适合直接比较。

## 10. 代码回归与静态检查

改动后运行全部测试：

```powershell
& $py -m pytest tests -q
```

对本项目改动模块运行静态检查：

```powershell
& $py -m pylint api\semantic api\retrieval api\prompts `
  api\memory\validated_memory.py api\evaluation `
  api\pipeline_v2 api\agents api\graph.py api\config.py
```

评测入口本身的离线冒烟：

```powershell
& $py -m api.evaluation.cli validate evaluation/datasets/smoke.example.jsonl
& $py -m api.evaluation.cli run evaluation/datasets/smoke.example.jsonl `
  --dry-run --output evaluation_results/smoke-dry-run.json
```

## 11. 常见问题定位

| 现象 | 优先检查 |
|---|---|
| `BIRD_MYSQL_PASSWORD must be set` | 设置密码，或使用 `--credentials-from-graph` |
| `gold_preflight` 失败 | MySQL 端口、账号、数据库导入、字符集和 Gold SQL 方言 |
| `Database context could not be loaded` | `evaluation_<graph_id>` 映射、Neo4j、Chroma 和 Schema 索引 |
| 大量 `follow-up` 或无 SQL | Relevancy、Analysis 结构化输出、Prompt 版本和 Schema 召回 |
| 请求超时 | `LLM_REQUEST_TIMEOUT_SECONDS`、阶段重试开关、模型端点和并发 |
| 候选通过率下降 | 先用 `compare --fail-on-regression`，再查看 Schema recall、语义违规和响应格式错误 |
| 延迟显著增加 | 查看 Markdown 的阶段 P50/P95，区分 Embedding、Analysis、Replan、Healer 和 Response |

评测失败时先保留原始 `report.json` 和对应 `report.md`，不要覆盖基线目录；同一目录覆盖报告会使后续比较失去可追溯性。

## 12. 推荐的最小工作流

```powershell
# 1. 生成输入
& $py evaluation/generate_bird_inputs.py `
  --source 'D:\PycharmProjects\data_analyze_agent\minidev_0703\mini_dev_mysql.json' `
  --output-dir evaluation/datasets --stratified-size 50 --seed 42

# 2. 校验输入
& $py -m api.evaluation.cli validate `
  evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --dialect mysql

# 3. 运行 11 题 Smoke
$env:BIRD_MYSQL_PASSWORD = '<your-bird-eval-password>'
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_smoke_11.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/smoke_11/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/smoke_11/report.md `
  --max-concurrency 1

# 4. 确认 Smoke 稳定后运行分层 50 题
& $py evaluation/run_bird_mysql.py `
  --dataset evaluation/datasets/bird_mini_dev_mysql_oracle-evidence_stratified_50.jsonl `
  --report evaluation_results/bird/mini_dev/mysql/stratified_50/report.json `
  --markdown-report evaluation_results/bird/mini_dev/mysql/stratified_50/report.md `
  --max-concurrency 1

# 5. 比较 Legacy 与改进链路
& $py -m api.evaluation.cli compare `
  evaluation_results/bird/mini_dev/mysql/baseline/report.json `
  evaluation_results/bird/mini_dev/mysql/candidate/report.json `
  --output evaluation_results/bird/mini_dev/mysql/comparison.json `
  --fail-on-regression
```

每次改变模型或 Pipeline 开关，都应新建独立的报告目录，并在 Markdown 报告中记录模型、数据集版本、数据库端口、并发和所有 feature flag。
