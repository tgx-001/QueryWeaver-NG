# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-mimo-v2.5-rel1024`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> JSON 源文件：`report_mimo.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 7 |
| 失败 | 4 |
| Error | 0 |
| 原有 Pass Rate | 63.64% |
| Text2SQL 执行准确率 | 63.64% （7/11） |
| Pipeline 端到端成功率 | 63.64% |
| 累计 Runner 耗时 | 599.95 秒 |
| 平均每题耗时 | 54.54 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 11 |
| knowledge_track | oracle-evidence |
| memory_enabled | 禁用 |
| model | mimo-v2.5 |
| pipeline_v2_enabled | 启用 |
| relevancy_output_limit | 1024 |
| relevancy_timeout_seconds | 60.0 |
| sql_governance_enabled | 启用 |
| sql_governance_mode | observe |
| user_rules_enabled | 禁用 |

## 问题分布

| Issue Tag | 数量 |
|---|---:|
| result_mismatch:column_mismatch | 3 |
| result_mismatch:row_mismatch | 1 |

## 逐题结果

| 用例 | 状态 | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | passed | 通过 | 通过 | 46.55 | — |
| `bird-mini-dev-mysql-1149` | failed | 失败 | 失败 | 99.95 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1312` | passed | 通过 | 通过 | 16.28 | — |
| `bird-mini-dev-mysql-1471` | failed | 失败 | 失败 | 29.10 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-195` | passed | 通过 | 通过 | 27.35 | — |
| `bird-mini-dev-mysql-340` | failed | 失败 | 失败 | 52.11 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-5` | passed | 通过 | 通过 | 83.61 | — |
| `bird-mini-dev-mysql-531` | failed | 失败 | 失败 | 92.05 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-717` | passed | 通过 | 通过 | 38.68 | — |
| `bird-mini-dev-mysql-846` | passed | 通过 | 通过 | 27.79 | — |
| `bird-mini-dev-mysql-89` | passed | 通过 | 通过 | 86.47 | — |

## 失败详情

### `bird-mini-dev-mysql-1149`

- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：99.95 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT 
  CASE 
    WHEN SUM(CASE WHEN SEX = 'M' AND Admission = '+' THEN 1 ELSE 0 END) > SUM(CASE WHEN SEX = 'M' AND Admission = '-' THEN 1 ELSE 0 END) THEN 'in-patient' 
    WHEN SUM(CASE WHEN SEX = 'M' AND Admission = '+' THEN 1 ELSE 0 END) < SUM(CASE WHEN SEX = 'M' AND Admission = '-' THEN 1 ELSE 0 END) THEN 'outpatient' 
    ELSE 'equal' 
  END AS more_category,
  ROUND(
    (SUM(CASE WHEN SEX = 'M' AND Admission = '+' THEN 1 ELSE 0 END) - SUM(CASE WHEN SEX = 'M' AND Admission = '-' THEN 1 ELSE 0 END)) * 100.0 / 
    SUM(CASE WHEN SEX = 'M' AND Admission = '-' THEN 1 ELSE 0 END), 
    2
  ) AS percentage_deviation
FROM patient
WHERE SEX = 'M';
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````

### `bird-mini-dev-mysql-1471`

- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：29.10 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT (SUM(CASE WHEN Currency = 'EUR' THEN 1 ELSE 0 END) / SUM(CASE WHEN Currency = 'CZK' THEN 1 ELSE 0 END)) AS ratio_eur_to_czk FROM customers;
````

Gold SQL：

````sql
SELECT  CAST(SUM(CASE WHEN `Currency` = 'EUR' THEN 1 ELSE 0 END) AS DOUBLE) / SUM(CASE WHEN `Currency` = 'CZK' THEN 1 ELSE 0 END) FROM `customers`
````

### `bird-mini-dev-mysql-340`

- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：52.11 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 25061 | 25061 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT id, name FROM cards WHERE cardKingdomFoilId IS NOT NULL AND cardKingdomId IS NOT NULL;
````

Gold SQL：

````sql
SELECT
  `id`
FROM `cards`
WHERE
  NOT `cardKingdomFoilId` IS NULL AND NOT `cardKingdomId` IS NULL
````

### `bird-mini-dev-mysql-531`

- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：92.05 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DisplayName, Reputation FROM users WHERE DisplayName IN ('Harlan', 'Jarrod Dixon') ORDER BY Reputation DESC LIMIT 1;
````

Gold SQL：

````sql
SELECT
  `DisplayName`
FROM `users`
WHERE
  `DisplayName` IN ('Harlan', 'Jarrod Dixon')
  AND `Reputation` = (
    SELECT
      MAX(`Reputation`)
    FROM `users`
    WHERE
      `DisplayName` IN ('Harlan', 'Jarrod Dixon')
  )
````
