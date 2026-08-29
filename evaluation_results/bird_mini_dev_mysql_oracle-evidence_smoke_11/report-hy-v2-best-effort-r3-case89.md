# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-case-89`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy-v2-best-effort-r3-case89.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 1 |
| 通过 | 0 |
| 失败 | 1 |
| Error | 0 |
| 原有 Pass Rate | 0.00% |
| Text2SQL 执行准确率 | 0.00% （0/1） |
| Pipeline 端到端成功率 | 0.00% |
| 累计 Runner 耗时 | 86.02 秒 |
| 平均每题耗时 | 86.02 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 1 | 1 | 100.00% | 44433.06 | 44433.06 | 44433.06 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 1 |
| `context_fanout` | 1 | 1 | 100.00% | 23860.46 | 23860.46 | 23860.46 | 0 | — |
| `database_context` | 1 | 1 | 100.00% | 4.32 | 4.32 | 4.32 | 0 | — |
| `execution` | 1 | 1 | 100.00% | 52.15 | 52.15 | 52.15 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 1 | 1 | 100.00% | 17553.94 | 17553.94 | 17553.94 | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `semantic_context` | 1 | 1 | 100.00% | 5.63 | 5.63 | 5.63 | 0 | — |
| `semantic_validation` | 1 | 1 | 100.00% | 2.57 | 2.57 | 2.57 | 0 | — |
| `sql_governance` | 1 | 1 | 100.00% | 9.78 | 9.78 | 9.78 | 0 | — |

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 1 |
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
| result_mismatch:row_count_mismatch | 1 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| medium | 1 | 0（0.00%） | 1（100.00%） | 100.00% |
| **合计** | **1** | **0（0.00%）** | **1（100.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-89` | medium | failed | 失败 | 失败 | 86.02 | result_mismatch:row_count_mismatch |

## 失败详情

### `bird-mini-dev-mysql-89`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：86.02 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `disp_id` FROM `disp` LIMIT 100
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
