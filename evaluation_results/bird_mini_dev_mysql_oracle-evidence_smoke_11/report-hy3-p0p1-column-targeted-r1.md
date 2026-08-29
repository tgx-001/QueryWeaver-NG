# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird_mini_dev_mysql_oracle-evidence_targeted_89_846_1025_1149`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-p0p1-column-targeted-r1.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 4 |
| 通过 | 2 |
| 失败 | 2 |
| Error | 0 |
| 原有 Pass Rate | 50.00% |
| Text2SQL 执行准确率 | 50.00% （2/4） |
| Pipeline 端到端成功率 | 50.00% |
| 累计 Runner 耗时 | 452.17 秒 |
| 平均每题耗时 | 113.04 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 4 | 4 | 100.00% | 64490.03 | 127697.70 | 137818.17 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 1 |
| `context_fanout` | 4 | 4 | 100.00% | 22638.99 | 68883.37 | 76275.05 | 0 | — |
| `database_context` | 4 | 4 | 100.00% | 4.53 | 5.86 | 6.09 | 0 | — |
| `execution` | 4 | 4 | 100.00% | 59.42 | 70.99 | 71.99 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 4 | 4 | 100.00% | 7732.05 | 10084.51 | 10219.93 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 4 | 4 | 100.00% | 11.46 | 17.30 | 18.16 | 0 | — |

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 4 |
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
| missing_final_sql | 1 |
| result_mismatch:column_mismatch | 1 |
| unexpected_followup | 1 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 1 | 25.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 1 | 25.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 1 | 25.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 历史 trace 中出现确定性探针（新方案仅记录可用性，不作为最终 SQL） |
| semantic mismatch | 1 | 25.00% | SQL 可执行但结果与 Gold 不等价 |
| execution failure | 0 | 0.00% | SQL Runner 或数据库执行失败 |

### 细粒度 Schema/Replan 原因

| Reason | 用例数 |
|---|---:|
| `no_rewrite_descriptions` | 0 |
| `supplementary_retrieval_error` | 0 |
| `no_new_tables` | 0 |
| `neighbor_no_new_tables` | 0 |
| `schema_fingerprint_unchanged` | 0 |
| `max_rounds_exhausted` | 1 |
| `analysis_still_not_translatable` | 0 |
| `no_schema_progress` | 0 |
| `schema_fingerprint_repeated` | 0 |
| `neighbor_no_schema_progress` | 0 |

### Analysis 不可转换原因

| 原因 | 用例数 | 占全部用例 |
|---|---:|---:|
| `schema_gap` | 2 | 50.00% |
| `business_ambiguity` | 0 | 0.00% |
| `unsupported` | 0 | 0.00% |
| `model_uncertain` | 0 | 0.00% |

### Schema 重规划进展

| 进展类型 | 观测次数 |
|---|---:|
| `new_tables_only` | 0 |
| `new_columns_only` | 3 |
| `new_tables_and_columns` | 1 |
| `no_schema_progress` | 0 |
| `schema_fingerprint_repeated` | 0 |

### 列级 Schema 预算

| 指标 | 数量/比例 |
|---|---:|
| 检索命中列（观测累计） | 98 |
| 进入 Prompt 的保护列（观测累计） | 61 |
| 因硬预算丢弃的保护列（观测累计） | 0 |
| 保护列进入 Prompt 比例 | 62.24% |

### 探针兜底验收

| 指标 | 数量 |
|---|---:|
| 诊断探针可用（不作为最终 SQL） | 1 |
| 最终探针 SQL 数量（验收目标 0） | 0 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| medium | 4 | 2（50.00%） | 2（50.00%） | 100.00% |
| **合计** | **4** | **2（50.00%）** | **2（50.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | failed | 失败（未生成 SQL） | analysis or structured-output failure; reason=max_rounds_exhausted; source=initial_schema, rewrite_retrieval, fallback | 失败 | 失败 | 151.58 | missing_final_sql, unexpected_followup |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败（已生成 SQL） | semantic mismatch; recovery=recovered; source=fallback | 失败 | 失败 | 145.28 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 51.49 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 103.82 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1025`

- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; reason=max_rounds_exhausted; source=initial_schema, rewrite_retrieval, fallback
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：failed，尝试次数：2，失败码：Best-effort SQL fallback response failed validation
- 诊断探针可用（不执行/不作为最终 SQL）：通过

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | match, team_attributes, team, league, player, player_attributes | match, team_attributes, team, league, player, player_attributes | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.match_api_id, match.away_player_Y1, match.away_player_2, match.away_team_api_id, match.home_team_api_id, match.away_player_Y4, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_Y3, match.away_player_X2, match.home_player_7, match.home_player_Y2, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_n | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.match_api_id, match.away_player_Y1, match.away_player_2, match.away_team_api_id, match.home_team_api_id, match.away_player_Y4, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_Y3, match.away_player_X2, match.home_player_7, match.home_player_Y2, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_n | — | — | — | match, team_attributes, team, league, player, player_attributes |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_columns_only | match, team_attributes, team, player_attributes, league, player | — | match.league_id, match.away_team_goal, team_attributes.team_api_id, team_attributes.team_fifa_api_id, team.team_fifa_api_id, player_attributes.player_api_id | — | match.away_player_X11, team_attributes.chanceCreationPassing, team_attributes.chanceCreationPassingClass, team_attributes.chanceCreationPositioningClass, team_attributes.chanceCreationShooting, team_attributes.chanceCreationShootingClass, team_attributes.date, player_attributes.defensive_work_rate, player_attributes.dribbling, player_attributes.finishing, player_attributes.free_kick_accuracy, player_attributes.gk_diving | — | — | match, team_attributes, team, league, player, player_attributes |
| 7 | `schema_reexploration` | 2 | rewrite_retrieval | schema_gap | new_columns_only | match, team, league, team_attributes, player_attributes, player | — | match.league_id, match.home_team_goal, match.away_team_goal, match.match_api_id, match.away_team_api_id, team.team_long_name, team.team_api_id, team.team_short_name, team_attributes.team_api_id, team_attributes.team_fifa_api_id, player_attributes.player_api_id, player_attributes.gk_kicking, player.player_api_id | — | match.away_team_api_id, match.away_team_goal, match.home_team_goal, match.league_id, player_attributes.gk_kicking | — | player, player_attributes, team_attributes | match, team, league, team_attributes, player_attributes, player |
| 8 | `schema_reexploration` | 3 | rewrite_retrieval | schema_gap | new_columns_only | match, league, team, team_attributes, player_attributes, player | — | match.away_team_goal, match.home_team_goal, match.away_player_1, match.home_player_1, match.away_player_X1, match.home_player_7, match.away_player_2, match.home_player_2, match.away_player_Y1, match.home_player_3 | — | match.away_team_goal, match.home_player_1, match.home_player_2, match.home_player_3, match.home_player_7, match.home_team_goal | — | player, player_attributes, team_attributes | match, team, league, team_attributes, player_attributes, player |
| 10 | `analysis` | — | — | max_rounds_exhausted | — | — | — | — | — | — | — | — | match, team, league, team_attributes, player_attributes, player |

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; recovery=recovered; source=fallback
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | fallback（推断） | empty_result | — | — | — | — | — | — | — | — | — |
| 6 | `schema_retrieval` | — | fallback | — | — | examination, laboratory, patient | examination, laboratory, patient | — | — | — | — | — | examination, laboratory, patient |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | examination, laboratory, patient |

### `bird-mini-dev-mysql-846`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, results, laptimes, constructorstandings, drivers, qualifying | driverstandings, results, laptimes, constructorstandings, drivers, qualifying | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.fastestLapTime, results.raceId, results.driverId, results.fastestLapSpeed, results.fastestLap, results.laps, laptimes.raceId, laptimes.driverId, constructorstandings.raceId, drivers.driverRef, drivers.driverId, qualifying.driverId, qualifying.raceId, qualifying.qualifyId | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.fastestLapTime, results.raceId, results.driverId, results.fastestLapSpeed, results.fastestLap, results.laps, laptimes.raceId, laptimes.driverId, constructorstandings.raceId, drivers.driverRef, drivers.driverId, qualifying.driverId, qualifying.raceId, qualifying.qualifyId | — | — | — | driverstandings, results, laptimes, constructorstandings, drivers, qualifying |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, results, laptimes, constructorstandings, drivers, qualifying |

### `bird-mini-dev-mysql-89`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, order, loan, card, trans, client | account, order, loan, card, trans, client | account.account_id, account.date, account.district_id, order.account_id, order.bank_to, order.account_to, loan.account_id, loan.date, card.card_id, card.issued, card.disp_id, trans.account_id, trans.trans_id, trans.date, client.client_id, client.district_id | account.account_id, account.date, account.district_id, order.account_id, order.bank_to, order.account_to, loan.account_id, loan.date, card.card_id, card.issued, card.disp_id, trans.account_id, trans.trans_id, trans.date, client.client_id, client.district_id | — | — | — | account, order, loan, card, trans, client |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, client, trans, district, order, disp | district, disp | account.district_id, client.district_id, trans.k_symbol, district.district_id, order.k_symbol, order.bank_to, order.account_id, disp.account_id | — | district.district_id, district.A10, district.A11, district.A12, district.A13, district.A14, district.A15, district.A16, district.A2, district.A3, district.A4, district.A5, district.A6, district.A7, district.A8, district.A9, disp.account_id, disp.client_id, disp.disp_id, disp.type | — | loan, card, order | account, trans, client, district, order, disp |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, trans, client, district, order, disp |


## 失败详情

### `bird-mini-dev-mysql-1025`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; reason=max_rounds_exhausted; source=initial_schema, rewrite_retrieval, fallback
- 问题：missing_final_sql, unexpected_followup
- Runner 耗时：151.58 秒

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; recovery=recovered; source=fallback
- 问题：result_mismatch:column_mismatch
- Runner 耗时：145.28 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT 
  CASE 
    WHEN inp > outp THEN 'in-patient'
    WHEN outp > inp THEN 'outpatient'
    ELSE 'equal'
  END AS `more_group`,
  (CAST(inp AS DOUBLE) / NULLIF(outp, 0) - 1) * 100.0 AS `deviation_percentage`
FROM (
  SELECT 
    COUNT(CASE WHEN `Admission` = '+' THEN `ID` END) AS inp,
    COUNT(CASE WHEN `Admission` = '-' THEN `ID` END) AS outp
  FROM `patient`
  WHERE `SEX` = 'M' AND `Admission` IN ('+', '-')
) t;
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````
