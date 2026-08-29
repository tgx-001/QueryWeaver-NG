# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy-v2-best-effort-r5.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 8 |
| 失败 | 3 |
| Error | 0 |
| 原有 Pass Rate | 72.73% |
| Text2SQL 执行准确率 | 72.73% （8/11） |
| Pipeline 端到端成功率 | 72.73% |
| 累计 Runner 耗时 | 917.19 秒 |
| 平均每题耗时 | 83.38 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 32632.80 | 64949.33 | 71771.44 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 2 |
| `context_fanout` | 11 | 11 | 100.00% | 23443.11 | 74281.10 | 90928.26 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 4.56 | 11.22 | 11.84 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 85.52 | 451.21 | 755.20 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 10528.44 | 24939.29 | 25107.65 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `semantic_context` | 11 | 11 | 100.00% | 6.79 | 27.63 | 28.52 | 0 | — |
| `semantic_validation` | 11 | 11 | 100.00% | 7.66 | 42.37 | 56.09 | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 12.72 | 48.31 | 55.80 | 0 | — |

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
| result_mismatch:row_count_mismatch | 2 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 7 | 7（100.00%） | 0（0.00%） | 63.64% |
| medium | 4 | 1（25.00%） | 3（75.00%） | 36.36% |
| **合计** | **11** | **8（72.73%）** | **3（27.27%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | passed | 通过 | 通过 | 90.10 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败 | 失败 | 75.58 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过 | 通过 | 47.75 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过 | 通过 | 135.50 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过 | 通过 | 56.05 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过 | 通过 | 82.05 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过 | 通过 | 69.22 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过 | 通过 | 53.97 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过 | 通过 | 56.95 | — |
| `bird-mini-dev-mysql-846` | medium | failed | 失败 | 失败 | 95.36 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-89` | medium | failed | 失败 | 失败 | 154.66 | result_mismatch:row_count_mismatch |

## 失败详情

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：75.58 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CASE WHEN SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) > SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) THEN 'in-patient' ELSE 'outpatient' END AS more_group, CAST(SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END), 0) * 100.0 AS percentage FROM patient WHERE SEX = 'M' AND Admission IN ('+', '-');
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````

### `bird-mini-dev-mysql-846`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：95.36 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 5 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `resultId` FROM `results` LIMIT 100
````

Gold SQL：

````sql
SELECT
  `T2`.`driverRef`
FROM `qualifying` AS `T1`
INNER JOIN `drivers` AS `T2`
  ON `T2`.`driverId` = `T1`.`driverId`
WHERE
  `T1`.`raceId` = 20
ORDER BY
  `T1`.`q1` DESC
LIMIT 5
````

### `bird-mini-dev-mysql-89`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：154.66 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `trans_id` FROM `trans` LIMIT 100
````

Gold SQL：

````sql
SELECT
  COUNT(`T2`.`account_id`)
FROM `district` AS `T1`
INNER JOIN `account` AS `T2`
  ON `T1`.`district_id` = `T2`.`district_id`
WHERE
  `T1`.`A3` = 'east Bohemia' AND `T2`.`frequency` = 'POPLATEK PO OBRATU'
````
