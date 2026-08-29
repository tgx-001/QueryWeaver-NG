# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird_mini_dev_mysql_oracle-evidence_case_1149`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-p0p1-column-case1149-r3.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 1 |
| 通过 | 1 |
| 失败 | 0 |
| Error | 0 |
| 原有 Pass Rate | 100.00% |
| Text2SQL 执行准确率 | 100.00% （1/1） |
| Pipeline 端到端成功率 | 100.00% |
| 累计 Runner 耗时 | 60.05 秒 |
| 平均每题耗时 | 60.05 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 1 | 1 | 100.00% | 37257.74 | 37257.74 | 37257.74 | 0 | — |
| `context_fanout` | 1 | 1 | 100.00% | 12255.89 | 12255.89 | 12255.89 | 0 | — |
| `database_context` | 1 | 1 | 100.00% | 4.32 | 4.32 | 4.32 | 0 | — |
| `execution` | 1 | 1 | 100.00% | 37.79 | 37.79 | 37.79 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 1 | 1 | 100.00% | 10371.48 | 10371.48 | 10371.48 | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 1 | 1 | 100.00% | 18.47 | 18.47 | 18.47 | 0 | — |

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
| — | 0 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 0 | 0.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 0 | 0.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 历史 trace 中出现确定性探针（新方案仅记录可用性，不作为最终 SQL） |
| semantic mismatch | 0 | 0.00% | SQL 可执行但结果与 Gold 不等价 |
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
| `no_schema_progress` | 0 |
| `schema_fingerprint_repeated` | 0 |
| `neighbor_no_schema_progress` | 0 |

### Analysis 不可转换原因

| 原因 | 用例数 | 占全部用例 |
|---|---:|---:|
| `schema_gap` | 0 | 0.00% |
| `business_ambiguity` | 0 | 0.00% |
| `unsupported` | 0 | 0.00% |
| `model_uncertain` | 0 | 0.00% |

### Schema 重规划进展

| 进展类型 | 观测次数 |
|---|---:|
| `new_tables_only` | 0 |
| `new_columns_only` | 0 |
| `new_tables_and_columns` | 0 |
| `no_schema_progress` | 0 |
| `schema_fingerprint_repeated` | 0 |

### 列级 Schema 预算

| 指标 | 数量/比例 |
|---|---:|
| 检索命中列（观测累计） | 12 |
| 进入 Prompt 的保护列（观测累计） | 12 |
| 因硬预算丢弃的保护列（观测累计） | 0 |
| 保护列进入 Prompt 比例 | 100.00% |

### 探针兜底验收

| 指标 | 数量 |
|---|---:|
| 诊断探针可用（不作为最终 SQL） | 0 |
| 最终探针 SQL 数量（验收目标 0） | 0 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| medium | 1 | 1（100.00%） | 0（0.00%） | 100.00% |
| **合计** | **1** | **1（100.00%）** | **0（0.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1149` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 60.05 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | patient, examination, laboratory | patient, examination, laboratory | patient.SEX, patient.Diagnosis, patient.Description, examination.Diagnosis, examination.Thrombosis, laboratory.APTT, laboratory.T-CHO, laboratory.PIC, laboratory.TAT2, laboratory.TAT, laboratory.WBC, laboratory.GOT | patient.SEX, patient.Diagnosis, patient.Description, examination.Diagnosis, examination.Thrombosis, laboratory.APTT, laboratory.T-CHO, laboratory.PIC, laboratory.TAT2, laboratory.TAT, laboratory.WBC, laboratory.GOT | — | — | — | patient, examination, laboratory |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | patient, examination, laboratory |


## 失败详情

全部用例通过。
