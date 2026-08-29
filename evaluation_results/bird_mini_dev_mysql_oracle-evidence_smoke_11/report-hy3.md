# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 9 |
| 失败 | 2 |
| Error | 0 |
| 原有 Pass Rate | 81.82% |
| Text2SQL 执行准确率 | 81.82% （9/11） |
| Pipeline 端到端成功率 | 81.82% |
| 累计 Runner 耗时 | 863.95 秒 |
| 平均每题耗时 | 78.54 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 32098.56 | 87032.77 | 90353.16 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 2 |
| `context_fanout` | 11 | 11 | 100.00% | 23252.94 | 29798.46 | 32428.32 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 4.25 | 5.91 | 6.05 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 55.40 | 172.55 | 255.03 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 10342.59 | 27524.63 | 35683.19 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 11.48 | 24.91 | 29.32 | 0 | — |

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
| result_mismatch:row_count_mismatch | 2 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 0 | 0.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 2 | 18.18% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 2 | 18.18% | 模型兜底改用确定性的真实 Schema 探测 SQL |
| semantic mismatch | 2 | 18.18% | SQL 可执行但结果与 Gold 不等价 |
| execution failure | 0 | 0.00% | SQL Runner 或数据库执行失败 |

### 细粒度 Schema/Replan 原因

| Reason | 用例数 |
|---|---:|
| `no_rewrite_descriptions` | 1 |
| `supplementary_retrieval_error` | 0 |
| `no_new_tables` | 1 |
| `neighbor_no_new_tables` | 1 |
| `schema_fingerprint_unchanged` | 0 |
| `max_rounds_exhausted` | 0 |
| `analysis_still_not_translatable` | 0 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 7 | 7（100.00%） | 0（0.00%） | 63.64% |
| medium | 4 | 2（50.00%） | 2（50.00%） | 36.36% |
| **合计** | **11** | **9（81.82%）** | **2（18.18%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | failed | 失败（已生成 SQL） | deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback | 失败 | 失败 | 137.70 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败（已生成 SQL） | deterministic probe; reason=no_rewrite_descriptions; source=initial_schema, fallback | 失败 | 失败 | 111.61 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 37.82 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 62.52 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 51.76 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 83.91 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 93.80 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 53.84 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 55.58 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 106.18 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 69.23 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1025`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | match, team, team_attributes, player_attributes, league, player | match, team, team_attributes, player_attributes, league, player | — | match, team, team_attributes, player_attributes, league, player |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | no_new_tables | match, team_attributes, player_attributes, league, team, player | — | — | match, team, team_attributes, player_attributes, league, player |
| 7 | `schema_reexploration` | 1 | neighbor | — | match, team_attributes, player_attributes, team, player, league, country | country | — | match, team_attributes, player_attributes, team, player, league, country |
| 8 | `schema_reexploration` | 2 | rewrite_retrieval | no_new_tables | match, league, team, country, team_attributes, player_attributes | — | player, player_attributes, team_attributes | match, team_attributes, player_attributes, team, player, league, country |
| 9 | `schema_reexploration` | 2 | neighbor | neighbor_no_new_tables | match, league, team, country, team_attributes, player_attributes | — | player, player_attributes, team_attributes | match, team_attributes, player_attributes, team, player, league, country |
| 11 | `analysis` | — | fallback | neighbor_no_new_tables | — | — | — | match, team_attributes, player_attributes, team, player, league, country |

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_rewrite_descriptions; source=initial_schema, fallback

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | patient, laboratory, examination | patient, laboratory, examination | — | patient, laboratory, examination |
| 7 | `analysis` | — | fallback | no_rewrite_descriptions | — | — | — | patient, laboratory, examination |

### `bird-mini-dev-mysql-1312`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | member, attendance, major, expense, income, budget | member, attendance, major, expense, income, budget | — | member, attendance, major, expense, income, budget |
| 6 | `analysis` | — | — | — | — | — | — | member, attendance, major, expense, income, budget |

### `bird-mini-dev-mysql-1471`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | customers, transactions_1k, yearmonth, products, gasstations | customers, transactions_1k, yearmonth, products, gasstations | — | customers, transactions_1k, yearmonth, products, gasstations |
| 6 | `analysis` | — | — | — | — | — | — | customers, transactions_1k, yearmonth, products, gasstations |

### `bird-mini-dev-mysql-195`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | bond, atom, connected, molecule | bond, atom, connected, molecule | — | bond, atom, connected, molecule |
| 6 | `analysis` | — | — | — | — | — | — | bond, atom, connected, molecule |

### `bird-mini-dev-mysql-340`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | cards, sets, rulings, foreign_data, set_translations, legalities | cards, sets, rulings, foreign_data, set_translations, legalities | — | cards, sets, rulings, foreign_data, set_translations, legalities |
| 6 | `analysis` | — | — | — | — | — | — | cards, sets, rulings, foreign_data, set_translations, legalities |

### `bird-mini-dev-mysql-5`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | frpm, satscores, schools | frpm, satscores, schools | — | frpm, satscores, schools |
| 6 | `analysis` | — | — | — | — | — | — | frpm, satscores, schools |

### `bird-mini-dev-mysql-531`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | comments, posts, users, posthistory, badges, tags | comments, posts, users, posthistory, badges, tags | — | comments, posts, users, posthistory, badges, tags |
| 6 | `analysis` | — | — | — | — | — | — | comments, posts, users, posthistory, badges, tags |

### `bird-mini-dev-mysql-717`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | superhero, superpower, hero_power, hero_attribute, attribute, colour | superhero, superpower, hero_power, hero_attribute, attribute, colour | — | superhero, superpower, hero_power, hero_attribute, attribute, colour |
| 6 | `analysis` | — | — | — | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, colour |

### `bird-mini-dev-mysql-846`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema, rewrite_retrieval

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | results, driverstandings, qualifying, constructorstandings, laptimes, constructorresults | results, driverstandings, qualifying, constructorstandings, laptimes, constructorresults | — | results, driverstandings, qualifying, constructorstandings, laptimes, constructorresults |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | — | driverstandings, results, laptimes, qualifying, drivers, constructorstandings | drivers | constructorstandings, constructorresults | results, driverstandings, qualifying, laptimes, drivers, constructorstandings |
| 7 | `analysis` | — | — | — | — | — | — | results, driverstandings, qualifying, laptimes, drivers, constructorstandings |

### `bird-mini-dev-mysql-89`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | account, order, trans, district, client, disp | account, order, trans, district, client, disp | — | account, order, trans, district, client, disp |
| 6 | `analysis` | — | — | — | — | — | — | account, order, trans, district, client, disp |


## 失败详情

### `bird-mini-dev-mysql-1025`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：137.70 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `id` FROM `match` LIMIT 100
````

Gold SQL：

````sql
SELECT  `t2`.`name` FROM `Match` AS `t1` INNER JOIN `League` AS `t2`
  ON `t1`.`league_id` = `t2`.`id`
WHERE
  `t1`.`season` = '2015/2016'
GROUP BY
  `t2`.`name`
ORDER BY
  SUM(`t1`.`home_team_goal` + `t1`.`away_team_goal`) DESC
LIMIT 1
````

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_rewrite_descriptions; source=initial_schema, fallback
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：111.61 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `ID` FROM `patient` LIMIT 100
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````
