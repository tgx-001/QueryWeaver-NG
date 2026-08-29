# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy-v2-best-effort-r6.json`  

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
| 累计 Runner 耗时 | 754.75 秒 |
| 平均每题耗时 | 68.61 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 28954.64 | 52422.19 | 55642.14 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 1 |
| `context_fanout` | 11 | 11 | 100.00% | 20562.63 | 45997.90 | 51851.06 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 3.96 | 4.57 | 4.74 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 47.44 | 439.19 | 712.72 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 11721.44 | 24127.87 | 27726.99 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `semantic_context` | 11 | 11 | 100.00% | 5.97 | 7.18 | 7.39 | 0 | — |
| `semantic_validation` | 11 | 11 | 100.00% | 5.63 | 11.24 | 13.38 | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 10.31 | 14.05 | 15.12 | 0 | — |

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
| result_mismatch:row_mismatch | 1 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 7 | 7（100.00%） | 0（0.00%） | 63.64% |
| medium | 4 | 2（50.00%） | 2（50.00%） | 36.36% |
| **合计** | **11** | **9（81.82%）** | **2（18.18%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | passed | 通过 | 通过 | 57.95 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败 | 失败 | 73.45 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过 | 通过 | 44.14 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过 | 通过 | 64.13 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过 | 通过 | 42.45 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过 | 通过 | 72.41 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过 | 通过 | 83.20 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过 | 通过 | 43.75 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过 | 通过 | 74.11 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过 | 通过 | 70.98 | — |
| `bird-mini-dev-mysql-89` | medium | failed | 失败 | 失败 | 128.17 | result_mismatch:row_mismatch |

## 失败详情

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：73.45 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CASE WHEN SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) > SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) THEN 'in-patient' WHEN SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) > SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) THEN 'outpatient' ELSE 'equal' END AS more_group, (CAST(SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) AS DOUBLE) - CAST(SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) AS DOUBLE)) / NULLIF(SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END), 0) * 100 AS deviation_percentage FROM patient WHERE SEX = 'M' AND Admission IN ('+', '-')
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````

### `bird-mini-dev-mysql-89`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：128.17 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT account_id) AS cnt FROM account WHERE frequency = 'POPLATEK PO OBRATU'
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
