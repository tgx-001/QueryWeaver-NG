# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-stress-89-846-1149`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-soft-pruning-new-anchor-r3.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 3 |
| 通过 | 2 |
| 失败 | 1 |
| Error | 0 |
| 原有 Pass Rate | 66.67% |
| Text2SQL 执行准确率 | 66.67% （2/3） |
| Pipeline 端到端成功率 | 66.67% |
| 累计 Runner 耗时 | 361.43 秒 |
| 平均每题耗时 | 120.48 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 3 | 3 | 100.00% | 61469.42 | 110895.89 | 116387.72 | 0 | — |
| `context_fanout` | 3 | 3 | 100.00% | 31557.03 | 44480.36 | 45916.28 | 0 | — |
| `database_context` | 3 | 3 | 100.00% | 4.99 | 6.15 | 6.28 | 0 | — |
| `execution` | 3 | 3 | 100.00% | 48.35 | 59.15 | 60.35 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 3 | 3 | 100.00% | 11611.47 | 17147.85 | 17763.00 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 3 | 3 | 100.00% | 11.19 | 22.26 | 23.49 | 0 | — |

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 3 |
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
| retrieval technical failure | 0 | 0.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 0 | 0.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 模型兜底改用确定性的真实 Schema 探测 SQL |
| semantic mismatch | 1 | 33.33% | SQL 可执行但结果与 Gold 不等价 |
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
| medium | 3 | 2（66.67%） | 1（33.33%） | 100.00% |
| **合计** | **3** | **2（66.67%）** | **1（33.33%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1149` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 149.13 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 110.92 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 101.38 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | examination, patient, laboratory | examination, patient, laboratory | — | examination, patient, laboratory |
| 6 | `analysis` | — | — | — | — | — | — | examination, patient, laboratory |

### `bird-mini-dev-mysql-846`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema, rewrite_retrieval

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | driverstandings, results, qualifying, laptimes, constructorstandings, constructorresults | driverstandings, results, qualifying, laptimes, constructorstandings, constructorresults | — | driverstandings, results, qualifying, laptimes, constructorstandings, constructorresults |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | — | driverstandings, results, constructorstandings, qualifying, constructorresults, laptimes, drivers | drivers | — | driverstandings, results, constructorstandings, qualifying, constructorresults, laptimes, drivers |
| 7 | `analysis` | — | — | — | — | — | — | driverstandings, results, constructorstandings, qualifying, constructorresults, laptimes, drivers |

### `bird-mini-dev-mysql-89`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema, rewrite_retrieval

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | account, trans, order, card, loan, disp | account, trans, order, card, loan, disp | — | account, trans, order, card, loan, disp |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | — | account, order, disp, district, trans, card | district | — | account, order, disp, district, trans, card |
| 7 | `analysis` | — | — | — | — | — | — | account, order, disp, district, trans, card |


## 失败详情

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:column_mismatch
- Runner 耗时：149.13 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CASE WHEN SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) > SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) THEN 'in-patient' WHEN SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) < SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END) THEN 'outpatient' ELSE 'equal' END AS more_group, 100.0 * CAST(SUM(CASE WHEN Admission = '+' THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(SUM(CASE WHEN Admission = '-' THEN 1 ELSE 0 END), 0) AS percentage_deviation FROM patient WHERE SEX = 'M'
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````
