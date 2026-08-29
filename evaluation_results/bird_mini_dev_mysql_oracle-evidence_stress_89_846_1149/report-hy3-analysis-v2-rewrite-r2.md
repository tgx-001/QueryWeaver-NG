# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-stress-89-846-1149`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-analysis-v2-rewrite-r2.json`  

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
| 累计 Runner 耗时 | 283.32 秒 |
| 平均每题耗时 | 94.44 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 3 | 3 | 100.00% | 53601.22 | 105022.73 | 110736.24 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 1 |
| `context_fanout` | 3 | 3 | 100.00% | 18988.97 | 19747.36 | 19831.63 | 0 | — |
| `database_context` | 3 | 3 | 100.00% | 6.97 | 7.21 | 7.23 | 0 | — |
| `execution` | 3 | 3 | 100.00% | 44.67 | 77.10 | 80.70 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 3 | 3 | 100.00% | 15630.35 | 18311.40 | 18609.30 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 3 | 3 | 100.00% | 9.41 | 20.47 | 21.70 | 0 | — |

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
| result_mismatch:row_count_mismatch | 1 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 0 | 0.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 1 | 33.33% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 1 | 33.33% | 模型兜底改用确定性的真实 Schema 探测 SQL |
| semantic mismatch | 1 | 33.33% | SQL 可执行但结果与 Gold 不等价 |
| execution failure | 0 | 0.00% | SQL Runner 或数据库执行失败 |

### 细粒度 Schema/Replan 原因

| Reason | 用例数 |
|---|---:|
| `no_rewrite_descriptions` | 0 |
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
| medium | 3 | 2（66.67%） | 1（33.33%） | 100.00% |
| **合计** | **3** | **2（66.67%）** | **1（33.33%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1149` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 138.89 | — |
| `bird-mini-dev-mysql-846` | medium | failed | 失败（已生成 SQL） | deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback | 失败 | 失败 | 91.36 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 53.07 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | patient, examination, laboratory | patient, examination, laboratory | patient, examination, laboratory |
| 6 | `analysis` | — | — | — | — | — | patient, examination, laboratory |

### `bird-mini-dev-mysql-846`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | results, qualifying, driverstandings, constructorresults, constructorstandings, laptimes | results, qualifying, driverstandings, constructorresults, constructorstandings, laptimes | results, qualifying, driverstandings, constructorresults, constructorstandings, laptimes |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | no_new_tables | driverstandings, laptimes, results, constructorstandings, qualifying, constructorresults | — | driverstandings, laptimes, results, constructorstandings, qualifying, constructorresults |
| 7 | `schema_reexploration` | 1 | neighbor | neighbor_no_new_tables | driverstandings, laptimes, results, constructorstandings, qualifying, constructorresults | — | driverstandings, laptimes, results, constructorstandings, qualifying, constructorresults |
| 9 | `analysis` | — | fallback | neighbor_no_new_tables | — | — | results, qualifying, driverstandings, constructorresults, constructorstandings, laptimes |

### `bird-mini-dev-mysql-89`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema

| Trace | Stage | Round | Source | Reason | Returned tables | New tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | account, order, disp, trans, district, client | account, order, disp, trans, district, client | account, order, disp, trans, district, client |
| 6 | `analysis` | — | — | — | — | — | account, order, disp, trans, district, client |


## 失败详情

### `bird-mini-dev-mysql-846`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：deterministic probe; reason=no_new_tables, neighbor_no_new_tables; source=initial_schema, rewrite_retrieval, neighbor, fallback
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：91.36 秒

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
