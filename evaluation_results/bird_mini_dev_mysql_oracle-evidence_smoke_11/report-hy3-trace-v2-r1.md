# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-trace-v2-r1.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 10 |
| 失败 | 1 |
| Error | 0 |
| 原有 Pass Rate | 90.91% |
| Text2SQL 执行准确率 | 90.91% （10/11） |
| Pipeline 端到端成功率 | 90.91% |
| 累计 Runner 耗时 | 991.32 秒 |
| 平均每题耗时 | 90.12 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 28660.09 | 69982.12 | 100559.48 | 0 | — |
| `context_fanout` | 11 | 11 | 100.00% | 28219.38 | 85909.25 | 90216.83 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 6.39 | 7.30 | 7.36 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 55.31 | 546.80 | 905.16 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 8199.33 | 32430.93 | 40384.05 | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 9.56 | 17.41 | 19.63 | 0 | — |

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 11 |
| evaluation_mode | end_to_end |
| knowledge_track | oracle-evidence |
| memory_enabled | 禁用 |
| model | hy3 |
| pipeline_v2_enabled | 启用 |
| relevancy_output_limit | 256 |
| relevancy_timeout_seconds | 20.0 |
| sql_governance_enabled | 启用 |
| sql_governance_mode | observe |
| user_rules_enabled | 禁用 |

## 问题分布

| Issue Tag | 数量 |
|---|---:|
| result_mismatch:column_mismatch | 1 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 2 | 18.18% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 0 | 0.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 模型兜底改用确定性的真实 Schema 探测 SQL |
| semantic mismatch | 1 | 9.09% | SQL 可执行但结果与 Gold 不等价 |
| execution failure | 0 | 0.00% | SQL Runner 或数据库执行失败 |

### 细粒度 Schema/Replan 原因

| Reason | 用例数 |
|---|---:|
| `no_rewrite_descriptions` | 0 |
| `supplementary_retrieval_error` | 0 |
| `no_new_tables` | 0 |
| `neighbor_no_new_tables` | 0 |
| `schema_fingerprint_unchanged` | 0 |
| `max_rounds_exhausted` | 0 |
| `analysis_still_not_translatable` | 0 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 7 | 7（100.00%） | 0（0.00%） | 63.64% |
| medium | 4 | 3（75.00%） | 1（25.00%） | 36.36% |
| **合计** | **11** | **10（90.91%）** | **1（9.09%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 71.62 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 175.91 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过（已生成 SQL） | retrieval technical failure; recovery=recovered; source=fallback | 通过 | 通过 | 102.52 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 69.97 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 42.61 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 72.12 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 91.00 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 61.22 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过（已生成 SQL） | retrieval technical failure; recovery=recovered; source=fallback | 通过 | 通过 | 114.02 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 125.13 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 65.19 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1025`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | league, match, player, team, player_attributes, team_attributes | league, match, player, team, player_attributes, team_attributes | league, match, player, team, player_attributes, team_attributes |
| 6 | `analysis` | — | — | — | — | — | league, match, player, team, player_attributes, team_attributes |

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | examination, laboratory, patient | examination, laboratory, patient | examination, laboratory, patient |
| 6 | `analysis` | — | — | — | — | — | examination, laboratory, patient |

### `bird-mini-dev-mysql-1312`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：retrieval technical failure; recovery=recovered; source=fallback

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | fallback（推断） | empty_result | — | — | — |
| 6 | `schema_retrieval` | — | fallback | — | attendance, budget, event, expense, income, major, member, zip_code | attendance, budget, event, expense, income, major, member, zip_code | attendance, budget, event, expense, income, major, member, zip_code |
| 7 | `analysis` | — | — | — | — | — | attendance, budget, event, expense, income, major, member, zip_code |

### `bird-mini-dev-mysql-1471`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | transactions_1k, customers, yearmonth, products, gasstations | transactions_1k, customers, yearmonth, products, gasstations | transactions_1k, customers, yearmonth, products, gasstations |
| 6 | `analysis` | — | — | — | — | — | transactions_1k, customers, yearmonth, products, gasstations |

### `bird-mini-dev-mysql-195`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | bond, atom, connected, molecule | bond, atom, connected, molecule | bond, atom, connected, molecule |
| 6 | `analysis` | — | — | — | — | — | bond, atom, connected, molecule |

### `bird-mini-dev-mysql-340`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | cards, sets, rulings, foreign_data, set_translations, legalities | cards, sets, rulings, foreign_data, set_translations, legalities | cards, sets, rulings, foreign_data, set_translations, legalities |
| 6 | `analysis` | — | — | — | — | — | cards, sets, rulings, foreign_data, set_translations, legalities |

### `bird-mini-dev-mysql-5`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | frpm, satscores, schools | frpm, satscores, schools | frpm, satscores, schools |
| 6 | `analysis` | — | — | — | — | — | frpm, satscores, schools |

### `bird-mini-dev-mysql-531`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | comments, users, posts, posthistory, tags, badges | comments, users, posts, posthistory, tags, badges | comments, users, posts, posthistory, tags, badges |
| 6 | `analysis` | — | — | — | — | — | comments, users, posts, posthistory, tags, badges |

### `bird-mini-dev-mysql-717`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：retrieval technical failure; recovery=recovered; source=fallback

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | fallback（推断） | context_fanout_timeout | — | — | — |
| 6 | `schema_retrieval` | — | fallback | — | alignment, attribute, colour, gender, hero_attribute, hero_power, publisher, race, superhero, superpower | alignment, attribute, colour, gender, hero_attribute, hero_power, publisher, race, superhero, superpower | alignment, attribute, colour, gender, hero_attribute, hero_power, publisher, race, superhero, superpower |
| 7 | `analysis` | — | — | — | — | — | alignment, attribute, colour, gender, hero_attribute, hero_power, publisher, race, superhero, superpower |

### `bird-mini-dev-mysql-846`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | results, driverstandings, qualifying, laptimes, drivers, constructorresults | results, driverstandings, qualifying, laptimes, drivers, constructorresults | results, driverstandings, qualifying, laptimes, drivers, constructorresults |
| 6 | `analysis` | — | — | — | — | — | results, driverstandings, qualifying, laptimes, drivers, constructorresults |

### `bird-mini-dev-mysql-89`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | account, trans, order, card, disp, district | account, trans, order, card, disp, district | account, trans, order, card, disp, district |
| 6 | `analysis` | — | — | — | — | — | account, trans, order, card, disp, district |


## 失败详情

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:column_mismatch
- Runner 耗时：175.91 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CASE WHEN SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) > SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) THEN 'in-patient' ELSE 'outpatient' END AS more_group, CAST(SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END), 0) * 100.0 AS deviation_percentage FROM patient WHERE SEX = 'M' AND Admission IN ('+', '-')
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````
