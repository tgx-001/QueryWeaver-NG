# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy-v2-best-effort-r2.json`  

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
| 累计 Runner 耗时 | 801.65 秒 |
| 平均每题耗时 | 72.88 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 10 | 10 | 90.91% | 27801.47 | 104088.99 | 156314.22 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 1 |
| `context_fanout` | 11 | 11 | 100.00% | 19567.52 | 57324.05 | 87786.75 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 3.94 | 12.40 | 13.94 | 0 | — |
| `error` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `execution` | 10 | 10 | 90.91% | 66.57 | 538.24 | 852.95 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 10 | 10 | 90.91% | 8437.24 | 20149.28 | 21064.51 | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `semantic_context` | 10 | 10 | 90.91% | 5.89 | 18.01 | 27.34 | 0 | — |
| `semantic_validation` | 10 | 10 | 90.91% | 7.01 | 21.94 | 23.38 | 0 | — |
| `sql_governance` | 10 | 10 | 90.91% | 11.22 | 44.27 | 48.17 | 0 | — |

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
| missing_final_sql | 1 |
| pipeline_error | 1 |
| result_mismatch:row_count_mismatch | 1 |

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
| `bird-mini-dev-mysql-1025` | medium | passed | 通过 | 通过 | 74.35 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败 | 失败 | 185.11 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过 | 通过 | 40.44 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过 | 通过 | 54.54 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过 | 通过 | 44.34 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过 | 通过 | 75.87 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过 | 通过 | 69.56 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过 | 通过 | 41.85 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过 | 通过 | 50.45 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过 | 通过 | 77.34 | — |
| `bird-mini-dev-mysql-89` | medium | failed | 失败 | 失败 | 87.79 | missing_final_sql, pipeline_error |

## 失败详情

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：185.11 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 100 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT `ID` FROM `examination` LIMIT 100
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
- 问题：missing_final_sql, pipeline_error
- Runner 耗时：87.79 秒
- 安全错误诊断：

  | error_code | initial_error_code | healer_error_code | execution_error_code | cause_type | provider_code | HTTP | retryable | attempts | reason_detail |
  |---|---|---|---|---|---|---:|---|---:|---|
  | schema_retrieval_empty | — | — | — | PipelineError | schema_retrieval_empty | — | 否 | — | — |
