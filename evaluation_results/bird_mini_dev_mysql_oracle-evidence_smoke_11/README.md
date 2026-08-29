# BIRD Mini-Dev MySQL Smoke Benchmark（11 库）

运行日期：2026-08-26  
评测轨道：Oracle Evidence（BIRD `evidence` 注入为每题 `instructions`）

## 运行画像

- 数据集：BIRD Mini-Dev MySQL，11 个数据库各取源文件中第一题，共 11 题。
- QueryWeaver 图：`evaluation_<db_id>`，每题只访问对应数据库图。
- 模型：分别测试 `mimo-v2.5` 与 `deepseek-v4-flash`，具体参数见各轮结果。
- Pipeline：默认 legacy（`PIPELINE_V2_ENABLED=false`）。
- SQL Governance：关闭（`SQL_GOVERNANCE_ENABLED=false`）。
- Memory：关闭；Graph User Rules：关闭，避免跨题污染和本地规则影响。
- MySQL：Docker `127.0.0.1:3307`，使用只读账号，11 条 gold SQL 均预检成功。
- 判分：执行结果等价；列按 SELECT 位置比较而忽略别名；gold 含 `ORDER BY` 时才要求行序一致。

## 三次运行结果

### A. 原始配置基线

- Relevancy：256 output tokens / 20 秒。
- 结果：0/11。
- 失败构成：10 题返回不完整或空的结构化内容，被 fail-closed 解析为 `Off-topic`；1 题 relevancy 超时。
- 根因：`mimo-v2.5` 会输出较长 reasoning，256 token 上限会在完整 JSON 生成前触发 `finish_reason=length`。
- 报告：`report.json`。

### B. Relevancy 兼容参数

- 仅对评测进程临时设置：1024 output tokens / 60 秒；未修改 `.env`。
- 结果：6/11 通过，Pass@1 = 54.55%。
- 非通过构成：3 题被 relevancy/analysis 转为追问；2 题发生模型服务错误或超时。
- 累计 runner 耗时：约 509 秒（串行，未计 gold 预检）。
- 报告：`report_relevancy1024.json`。

| 数据库 | 题号 | 难度 | 结果 | 说明 |
|---|---:|---|---|---|
| debit_card_specializing | 1471 | easy | error | 模型服务调用失败 |
| student_club | 1312 | easy | pass | 执行结果等价 |
| thrombosis_prediction | 1149 | medium | fail | relevancy 后转为追问，未生成 SQL |
| european_football_2 | 1025 | medium | pass | 初始 SQL 因保留字 `match` 语法失败，healer 修复后结果等价 |
| formula_1 | 846 | medium | fail | analysis 后转为追问，未生成 SQL |
| superhero | 717 | easy | pass | 执行结果等价 |
| codebase_community | 531 | easy | error | 模型服务请求超时 |
| card_games | 340 | easy | fail | relevancy 后转为追问，未生成 SQL |
| toxicology | 195 | easy | pass | 执行结果等价 |
| california_schools | 5 | easy | pass | 执行结果等价 |
| financial | 89 | medium | pass | 执行结果等价 |

按难度：easy 4/7，medium 2/4。本 Smoke 集没有 hard 题。

### C. DeepSeek V4 Flash

- 模型：`deepseek-v4-flash`。
- Runner：`bird-mysql-legacy-governance-off-deepseek-v4-flash-rel1024`。
- Relevancy：1024 output tokens / 60 秒。
- 结果：7/11 通过，Pass@1 = 63.64%，比 `mimo-v2.5` 兼容参数轮提高 9.09 个百分点。
- 非通过构成：3 题成功生成并执行 SQL，但结果不等价；1 题发生模型服务超时。
- 累计 runner 耗时：约 395.7 秒（串行，未计 gold 预检），比 `mimo-v2.5` 兼容参数轮约少 113.3 秒。
- 报告：`report_dsv4.json`。

| 数据库 | 题号 | 难度 | 结果 | 说明 |
|---|---:|---|---|---|
| debit_card_specializing | 1471 | easy | fail | SQL 逻辑接近 gold，但未转为浮点计算，MySQL 得到 `0.0657`，gold 为 `0.0657276995...`，超过 `1e-6` 容差 |
| student_club | 1312 | easy | pass | 执行结果等价 |
| thrombosis_prediction | 1149 | medium | fail | gold 只返回百分比 `83.1775...`；生成 SQL 多返回类别列，且比例为 `0.8318`，缺少乘以 100 |
| european_football_2 | 1025 | medium | pass | 出现 healing 阶段，最终 SQL 正确引用保留字 `match`，执行结果等价 |
| formula_1 | 846 | medium | pass | 执行结果等价 |
| superhero | 717 | easy | pass | 执行结果等价 |
| codebase_community | 531 | easy | pass | 执行结果等价 |
| card_games | 340 | easy | fail | 筛选条件和行数正确，但返回了 `name`；gold 要求返回 `id`，25,061 行结果哈希不一致 |
| toxicology | 195 | easy | pass | 执行结果等价 |
| california_schools | 5 | easy | pass | 执行结果等价 |
| financial | 89 | medium | error | 模型服务请求超时，未生成 SQL |

按难度：easy 5/7，medium 2/4。本 Smoke 集没有 hard 题。

与 `mimo-v2.5` 兼容参数轮相比，`deepseek-v4-flash` 的主要变化是：

- 通过数由 6 增至 7；模型错误由 2 降至 1。
- 11 题中 10 题生成了可执行 SQL，没有出现 `unexpected_followup` 或 `missing_final_sql`。
- `codebase_community` 和 `formula_1` 从 error/fail 变为通过；`financial` 则从通过变为模型超时。
- 失败重心从“门禁或分析阶段未生成 SQL”转为“SQL 已执行但投影列、百分比尺度或数值精度不正确”，更适合继续针对 SQL 语义做优化。

## 结论与下一步

评测数据、11 库隔离连接、schema 图、只读 SQL 执行、结果等价判分和 healer 事件采集均已打通。`deepseek-v4-flash` 在相同 legacy / Governance-off 画像下优于本次 `mimo-v2.5` 结果，并消除了 Smoke 集中的门禁误拒绝；当前主要问题转为 SQL 投影、比例尺度、数值精度以及偶发模型超时。

在运行 500 题全量前，建议对 `deepseek-v4-flash` 使用相同参数再复跑至少一次，区分稳定能力与单次超时/采样方差；随后再分别运行 legacy 与 Pipeline V2 / SQL Governance 配置，使用相同 JSONL 做 A/B 对比。对语义错误应优先补强“严格遵循问题要求的输出列”“百分比与比例单位”以及 MySQL 聚合除法精度规则。
