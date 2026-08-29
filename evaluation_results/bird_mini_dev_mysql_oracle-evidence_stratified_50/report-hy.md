# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel1024`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-stratified-50`  
> JSON 源文件：`report-hy.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 50 |
| 通过 | 23 |
| 失败 | 27 |
| Error | 0 |
| 原有 Pass Rate | 46.00% |
| Text2SQL 执行准确率 | 46.00% （23/50） |
| Pipeline 端到端成功率 | 46.00% |
| 累计 Runner 耗时 | 4400.49 秒 |
| 平均每题耗时 | 88.01 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。

## 运行配置

| 配置 | 值 |
|---|---|
| database_count | 11 |
| knowledge_track | oracle-evidence |
| memory_enabled | 禁用 |
| model | hy3 |
| pipeline_v2_enabled | 启用 |
| relevancy_output_limit | 1024 |
| relevancy_timeout_seconds | 60.0 |
| sql_governance_enabled | 启用 |
| sql_governance_mode | observe |
| user_rules_enabled | 禁用 |

## 问题分布

| Issue Tag | 数量 |
|---|---:|
| missing_final_sql | 2 |
| pipeline_error | 1 |
| result_mismatch:column_mismatch | 5 |
| result_mismatch:row_count_mismatch | 7 |
| result_mismatch:row_mismatch | 13 |
| unexpected_followup | 2 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 15 | 10（66.67%） | 5（33.33%） | 30.00% |
| medium | 25 | 12（48.00%） | 13（52.00%） | 50.00% |
| hard | 10 | 1（10.00%） | 9（90.00%） | 20.00% |
| **合计** | **50** | **23（46.00%）** | **27（54.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1002` | medium | failed | 失败 | 失败 | 101.86 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1003` | medium | passed | 通过 | 通过 | 84.66 | — |
| `bird-mini-dev-mysql-1025` | medium | passed | 通过 | 通过 | 89.80 | — |
| `bird-mini-dev-mysql-1036` | hard | failed | 失败 | 失败 | 122.39 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1115` | hard | failed | 失败 | 失败 | 79.00 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-112` | easy | passed | 通过 | 通过 | 105.96 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败 | 失败 | 81.84 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1157` | easy | passed | 通过 | 通过 | 58.91 | — |
| `bird-mini-dev-mysql-116` | hard | failed | 失败 | 失败 | 211.52 | missing_final_sql, unexpected_followup |
| `bird-mini-dev-mysql-1189` | hard | failed | 失败 | 失败 | 104.57 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1235` | medium | failed | 失败 | 失败 | 115.99 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1242` | hard | failed | 失败 | 失败 | 64.82 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1243` | hard | failed | 失败 | 失败 | 165.20 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1256` | medium | failed | 失败 | 失败 | 94.52 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1265` | medium | failed | 失败 | 失败 | 74.42 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1281` | medium | passed | 通过 | 通过 | 69.19 | — |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过 | 通过 | 39.78 | — |
| `bird-mini-dev-mysql-1387` | medium | failed | 失败 | 失败 | 95.79 | missing_final_sql, unexpected_followup |
| `bird-mini-dev-mysql-1389` | easy | passed | 通过 | 通过 | 77.28 | — |
| `bird-mini-dev-mysql-1390` | medium | passed | 通过 | 通过 | 78.86 | — |
| `bird-mini-dev-mysql-1394` | easy | passed | 通过 | 通过 | 44.90 | — |
| `bird-mini-dev-mysql-1471` | easy | failed | 失败 | 失败 | 96.50 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1476` | hard | failed | 失败 | 失败 | 69.16 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1505` | easy | failed | 失败 | 失败 | 66.50 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1506` | medium | failed | 失败 | 失败 | 87.49 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1509` | medium | passed | 通过 | 通过 | 61.74 | — |
| `bird-mini-dev-mysql-1521` | medium | passed | 通过 | 通过 | 70.39 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过 | 通过 | 56.07 | — |
| `bird-mini-dev-mysql-282` | hard | failed | 失败 | 失败 | 71.08 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-340` | easy | failed | 失败 | 失败 | 123.27 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-402` | medium | failed | 失败 | 失败 | 116.40 | pipeline_error, result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-472` | medium | passed | 通过 | 通过 | 89.97 | — |
| `bird-mini-dev-mysql-480` | medium | passed | 通过 | 通过 | 65.97 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过 | 通过 | 113.81 | — |
| `bird-mini-dev-mysql-531` | easy | failed | 失败 | 失败 | 62.97 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-571` | medium | passed | 通过 | 通过 | 81.18 | — |
| `bird-mini-dev-mysql-584` | medium | failed | 失败 | 失败 | 154.20 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-665` | medium | failed | 失败 | 失败 | 79.97 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-672` | medium | failed | 失败 | 失败 | 68.72 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-685` | medium | failed | 失败 | 失败 | 70.99 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-717` | easy | passed | 通过 | 通过 | 64.27 | — |
| `bird-mini-dev-mysql-733` | medium | passed | 通过 | 通过 | 67.32 | — |
| `bird-mini-dev-mysql-769` | hard | passed | 通过 | 通过 | 65.23 | — |
| `bird-mini-dev-mysql-798` | medium | failed | 失败 | 失败 | 73.54 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-846` | medium | passed | 通过 | 通过 | 91.25 | — |
| `bird-mini-dev-mysql-857` | easy | passed | 通过 | 通过 | 80.71 | — |
| `bird-mini-dev-mysql-872` | easy | passed | 通过 | 通过 | 103.36 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过 | 通过 | 86.33 | — |
| `bird-mini-dev-mysql-930` | easy | failed | 失败 | 失败 | 67.88 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-988` | hard | failed | 失败 | 失败 | 132.97 | result_mismatch:row_mismatch |

## 失败详情

### `bird-mini-dev-mysql-1002`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：101.86 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1","column_2"] | ["column_0","column_1","column_2","column_3"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CONCAT(d.forename, ' ', d.surname) AS full_name, d.nationality, r.name AS race_name FROM drivers d JOIN results res ON d.driverId = res.driverId JOIN races r ON res.raceId = r.raceId WHERE d.driverId = (SELECT driverId FROM drivers WHERE dob IS NOT NULL ORDER BY dob DESC LIMIT 1) ORDER BY r.date ASC LIMIT 1;
````

Gold SQL：

````sql
SELECT `T1`.`forename`, `T1`.`surname`, `T1`.`nationality`, `T3`.`name` FROM `drivers` AS `T1` INNER JOIN `driverStandings` AS `T2` ON `T1`.`driverId` = `T2`.`driverId` INNER JOIN `races` AS `T3` ON `T2`.`raceId` = `T3`.`raceId` ORDER BY `T1`.`dob` DESC LIMIT 1
````

### `bird-mini-dev-mysql-1036`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：122.39 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 136 | 128 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DISTINCT t.`team_long_name` FROM `team` t JOIN `team_attributes` ta ON t.`team_api_id` = ta.`team_api_id` WHERE YEAR(STR_TO_DATE(ta.`date`, '%Y-%m-%d %H:%i:%s')) = 2012 AND ta.`buildUpPlayPassing` IS NOT NULL AND ta.`buildUpPlayPassing` > (SELECT SUM(ta2.`buildUpPlayPassing`) / COUNT(t2.`team_long_name`) FROM `team_attributes` ta2 JOIN `team` t2 ON ta2.`team_api_id` = t2.`team_api_id` WHERE ta2.`buildUpPlayPassing` IS NOT NULL);
````

Gold SQL：

````sql
SELECT DISTINCT
  `t4`.`team_long_name`
FROM `Team_Attributes` AS `t3`
INNER JOIN `Team` AS `t4`
  ON `t3`.`team_api_id` = `t4`.`team_api_id`
WHERE
  SUBSTR(`t3`.`date`, 1, 4) = '2012'
  AND `t3`.`buildUpPlayPassing` > (
    SELECT
      CAST(SUM(`t2`.`buildUpPlayPassing`) AS DOUBLE) / COUNT(`t1`.`id`)
    FROM `Team` AS `t1`
    INNER JOIN `Team_Attributes` AS `t2`
      ON `t1`.`team_api_id` = `t2`.`team_api_id`
    WHERE
      DATE_FORMAT(CAST(`t2`.`date` AS DATETIME), '%Y') = '2012'
  )
````

### `bird-mini-dev-mysql-1115`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：79.00 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT ( (SELECT pa.overall_rating FROM player p JOIN player_attributes pa ON p.player_api_id = pa.player_api_id WHERE p.player_name = 'Landon Donovan' AND pa.date = '2013-07-12 00:00:00' LIMIT 1) - (SELECT pa.overall_rating FROM player p JOIN player_attributes pa ON p.player_api_id = pa.player_api_id WHERE p.player_name = 'Jordan Bowery' AND pa.date = '2013-07-12 00:00:00' LIMIT 1) ) / (SELECT pa.overall_rating FROM player p JOIN player_attributes pa ON p.player_api_id = pa.player_api_id WHERE p.player_name = 'Landon Donovan' AND pa.date = '2013-07-12 00:00:00' LIMIT 1) * 100 AS percentage
````

Gold SQL：

````sql
SELECT
  (
    SUM(
      CASE
        WHEN `t1`.`player_name` = 'Landon Donovan'
        THEN `t2`.`overall_rating`
        ELSE 0
      END
    ) * 1.0 - SUM(
      CASE WHEN `t1`.`player_name` = 'Jordan Bowery' THEN `t2`.`overall_rating` ELSE 0 END
    )
  ) * 100 / SUM(
    CASE
      WHEN `t1`.`player_name` = 'Landon Donovan'
      THEN `t2`.`overall_rating`
      ELSE 0
    END
  ) AS `LvsJ_percent`
FROM `Player` AS `t1`
INNER JOIN `Player_Attributes` AS `t2`
  ON `t1`.`player_fifa_api_id` = `t2`.`player_fifa_api_id`
WHERE
  SUBSTR(`t2`.`date`, 1, 10) = '2013-07-12'
````

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：81.84 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CASE WHEN `in_cnt` > `out_cnt` THEN 'in-patient' ELSE 'outpatient' END AS `more_group`, `in_cnt` / NULLIF(`out_cnt`, 0) AS `percentage` FROM (SELECT COUNT(CASE WHEN `Admission` = '+' THEN `ID` END) AS `in_cnt`, COUNT(CASE WHEN `Admission` = '-' THEN `ID` END) AS `out_cnt` FROM `patient` WHERE `SEX` = 'M') AS `counts`;
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `Admission` = '+' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / SUM(CASE WHEN `Admission` = '-' THEN 1 ELSE 0 END)
FROM `Patient`
WHERE
  `SEX` = 'M'
````

### `bird-mini-dev-mysql-116`

- 难度：hard
- 状态：failed
- 问题：missing_final_sql, unexpected_followup
- Runner 耗时：211.52 秒

### `bird-mini-dev-mysql-1189`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：104.57 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT e.ID) FROM examination e CROSS JOIN (SELECT AVG(`aCL IgM`) AS avg_val FROM examination) a WHERE e.Thrombosis = 2 AND e.ANA = 'S' AND e.`aCL IgM` > (a.avg_val + a.avg_val) * 0.2;
````

Gold SQL：

````sql
SELECT
  COUNT(*)
FROM `Examination`
WHERE
  `Thrombosis` = 2
  AND `ANA Pattern` = 'S'
  AND `aCL IgM` > (
    SELECT
      AVG(`aCL IgM`) * 1.2
    FROM `Examination`
    WHERE
      `Thrombosis` = 2 AND `ANA Pattern` = 'S'
  )
````

### `bird-mini-dev-mysql-1235`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：115.99 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1","column_2"] | ["column_0","column_1","column_2"] |
| 行数 | 73 | 73 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DISTINCT p.ID, p.Diagnosis, (YEAR(CURRENT_TIMESTAMP) - YEAR(p.Birthday)) AS age FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE l.RBC < 3.5;
````

Gold SQL：

````sql
SELECT DISTINCT
  `T1`.`Diagnosis`,
  `T1`.`ID`,
  DATE_FORMAT(CAST(CURRENT_TIMESTAMP() AS DATETIME), '%Y') - DATE_FORMAT(CAST(`T1`.`Birthday` AS DATETIME), '%Y')
FROM `Patient` AS `T1`
INNER JOIN `Laboratory` AS `T2`
  ON `T1`.`ID` = `T2`.`ID`
WHERE
  `T2`.`RBC` < 3.5
````

### `bird-mini-dev-mysql-1242`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：64.82 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 5 | 76 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DISTINCT p.ID FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE YEAR(l.Date) = 1984 AND l.PLT BETWEEN 100 AND 400 AND (YEAR(CURRENT_TIMESTAMP) - YEAR(p.Birthday)) < 50;
````

Gold SQL：

````sql
SELECT DISTINCT
  `T1`.`ID`
FROM `Patient` AS `T1`
INNER JOIN `Laboratory` AS `T2`
  ON `T1`.`ID` = `T2`.`ID`
WHERE
  `T2`.`PLT` BETWEEN 100 AND 400
  AND DATE_FORMAT(CAST(`T2`.`Date` AS DATETIME), '%Y') - DATE_FORMAT(CAST(`T1`.`Birthday` AS DATETIME), '%Y') < 50
  AND DATE_FORMAT(CAST(`T2`.`Date` AS DATETIME), '%Y') = '1984'
````

### `bird-mini-dev-mysql-1243`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：165.20 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT (SUM(CASE WHEN has_abn = 1 AND p_sex = 'F' AND age > 55 THEN 1 ELSE 0 END) / NULLIF(SUM(CASE WHEN has_abn = 1 AND age > 55 THEN 1 ELSE 0 END), 0) * 100) AS percentage FROM (SELECT p.ID, p.SEX AS p_sex, (YEAR(CURRENT_TIMESTAMP) - YEAR(p.Birthday)) AS age, MAX(CASE WHEN l.PT >= 14 THEN 1 ELSE 0 END) AS has_abn FROM patient p JOIN laboratory l ON p.ID = l.ID GROUP BY p.ID, p.SEX, p.Birthday) t;
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `T2`.`PT` >= 14 AND `T1`.`SEX` = 'F' THEN 1 ELSE 0 END) AS DOUBLE) * 100 / COUNT(CASE WHEN `T2`.`PT` >= 14 THEN 1 ELSE 0 END)
FROM `Patient` AS `T1`
INNER JOIN `Laboratory` AS `T2`
  ON `T1`.`ID` = `T2`.`ID`
WHERE
  DATE_FORMAT(CAST(CURRENT_TIMESTAMP() AS DATETIME), '%Y') - DATE_FORMAT(CAST(`T1`.`Birthday` AS DATETIME), '%Y') > 55
````

### `bird-mini-dev-mysql-1256`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：94.52 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT p.ID) FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE l.CRP = '+' AND p.Description IS NULL;
````

Gold SQL：

````sql
SELECT COUNT(T1.ID) FROM Patient AS T1 INNER JOIN Laboratory AS T2 ON T1.ID = T2.ID WHERE (T2.CRP = '+' ) AND T1.Description IS NULL;
````

### `bird-mini-dev-mysql-1265`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：74.42 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT p.ID) FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE p.Admission = '+' AND l.RNP IN ('-', '+-');
````

Gold SQL：

````sql
SELECT
  COUNT(DISTINCT `T1`.`ID`)
FROM `Patient` AS `T1`
INNER JOIN `Laboratory` AS `T2`
  ON `T1`.`ID` = `T2`.`ID`
WHERE
  `T2`.`RNP` = 'negative' OR `T2`.`RNP` = '0' AND `T1`.`Admission` = '+'
````

### `bird-mini-dev-mysql-1387`

- 难度：medium
- 状态：failed
- 问题：missing_final_sql, unexpected_followup
- Runner 耗时：95.79 秒

### `bird-mini-dev-mysql-1471`

- 难度：easy
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：96.50 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(CASE WHEN Currency = 'EUR' THEN CustomerID END) * 1.0 / COUNT(CASE WHEN Currency = 'CZK' THEN CustomerID END) AS ratio FROM customers;
````

Gold SQL：

````sql
SELECT  CAST(SUM(CASE WHEN `Currency` = 'EUR' THEN 1 ELSE 0 END) AS DOUBLE) / SUM(CASE WHEN `Currency` = 'CZK' THEN 1 ELSE 0 END) FROM `customers`
````

### `bird-mini-dev-mysql-1476`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：69.16 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT SUM(CASE WHEN c.Currency = 'CZK' THEN ym.Consumption ELSE 0 END) - SUM(CASE WHEN c.Currency = 'EUR' THEN ym.Consumption ELSE 0 END) AS consumption_difference FROM yearmonth ym JOIN customers c ON ym.CustomerID = c.CustomerID WHERE ym.Date BETWEEN '201201' AND '201212' AND c.Currency IN ('CZK', 'EUR');
````

Gold SQL：

````sql
SELECT
  SUM(CASE WHEN `T1`.`Currency` = 'CZK' THEN `T2`.`Consumption` ELSE 0 END) - SUM(CASE WHEN `T1`.`Currency` = 'EUR' THEN `T2`.`Consumption` ELSE 0 END)
FROM `customers` AS `T1`
INNER JOIN `yearmonth` AS `T2`
  ON `T1`.`CustomerID` = `T2`.`CustomerID`
WHERE
  SUBSTR(`T2`.`Date`, 1, 4) = '2012'
````

### `bird-mini-dev-mysql-1505`

- 难度：easy
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：66.50 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT c.CustomerID) FROM customers c JOIN yearmonth y ON c.CustomerID = y.CustomerID WHERE c.Currency = 'EUR' AND y.Consumption > 1000;
````

Gold SQL：

````sql
SELECT
  COUNT(*)
FROM `yearmonth` AS `T1`
INNER JOIN `customers` AS `T2`
  ON `T1`.`CustomerID` = `T2`.`CustomerID`
WHERE
  `T2`.`Currency` = 'EUR' AND `T1`.`Consumption` > 1000.00
````

### `bird-mini-dev-mysql-1506`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：87.49 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 933 | 21 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT p.Description FROM transactions_1k t JOIN gasstations g ON t.GasStationID = g.GasStationID JOIN products p ON t.ProductID = p.ProductID WHERE g.Country = 'CZE';
````

Gold SQL：

````sql
SELECT DISTINCT
  `T3`.`Description`
FROM `transactions_1k` AS `T1`
INNER JOIN `gasstations` AS `T2`
  ON `T1`.`GasStationID` = `T2`.`GasStationID`
INNER JOIN `products` AS `T3`
  ON `T1`.`ProductID` = `T3`.`ProductID`
WHERE
  `T2`.`Country` = 'CZE'
````

### `bird-mini-dev-mysql-282`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：71.08 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0","column_1"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT SUM(CASE WHEN a.`element` = 'h' THEN 1 ELSE 0 END) / COUNT(a.`element`) AS `ratio`, m.`label` FROM `molecule` m LEFT JOIN `atom` a ON m.`molecule_id` = a.`molecule_id` WHERE m.`molecule_id` = 'TR006' GROUP BY m.`molecule_id`, m.`label`;
````

Gold SQL：

````sql
WITH SubQuery AS (SELECT DISTINCT T1.atom_id, T1.element, T1.molecule_id, T2.label FROM atom AS T1 INNER JOIN molecule AS T2 ON T1.molecule_id = T2.molecule_id WHERE T2.molecule_id = 'TR006') SELECT CAST(COUNT(CASE WHEN element = 'h' THEN atom_id ELSE NULL END) AS DECIMAL(10,2)) / NULLIF(COUNT(atom_id), 0) AS ratio, label FROM SubQuery GROUP BY label
````

### `bird-mini-dev-mysql-340`

- 难度：easy
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：123.27 秒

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

### `bird-mini-dev-mysql-402`

- 难度：medium
- 状态：failed
- 问题：pipeline_error, result_mismatch:row_count_mismatch
- Runner 耗时：116.40 秒
- 安全错误诊断：

  | error_code | cause_type | provider_code | HTTP | retryable |
  |---|---|---|---:|---|
  | response_timeout | TimeoutError | — | — | 是 |

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 104 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT id, (SELECT COUNT(id) FROM cards WHERE isStorySpotlight = 1 AND isTextless = 0) * 100.0 / (SELECT COUNT(id) FROM cards) AS percentage FROM cards WHERE isStorySpotlight = 1 AND isTextless = 0 ORDER BY id;
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `isTextless` = 0  AND `isStorySpotlight` = 1 THEN 1 ELSE 0 END) AS DOUBLE) * 100 / COUNT(`id`)
FROM `cards`
````

### `bird-mini-dev-mysql-531`

- 难度：easy
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：62.97 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT Id, DisplayName FROM users WHERE DisplayName IN ('Harlan', 'Jarrod Dixon') ORDER BY Reputation DESC LIMIT 1;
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

### `bird-mini-dev-mysql-584`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：154.20 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1033 | 8 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT c.Text FROM posts p JOIN comments c ON c.UserId = p.LastEditorUserId WHERE p.Title = 'Why square the difference instead of taking the absolute value in standard deviation?'
````

Gold SQL：

````sql
SELECT
  `T2`.`Comment`
FROM `posts` AS `T1`
INNER JOIN `postHistory` AS `T2`
  ON `T1`.`Id` = `T2`.`PostId`
WHERE
  `T1`.`Title` = 'Why square the difference instead of taking the absolute value in standard deviation?'
````

### `bird-mini-dev-mysql-665`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：79.97 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(pl.Id) / 12.0 AS avg_monthly_links FROM postlinks pl JOIN posts p ON pl.PostId = p.Id WHERE YEAR(pl.CreationDate) = 2010 AND p.AnswerCount <= 2;
````

Gold SQL：

````sql
SELECT
  CAST(COUNT(`T1`.`Id`) AS DOUBLE) / 12
FROM `postLinks` AS `T1`
INNER JOIN `posts` AS `T2`
  ON `T1`.`PostId` = `T2`.`Id`
WHERE
  `T2`.`AnswerCount` <= 2
  AND DATE_FORMAT(CAST(`T1`.`CreationDate` AS DATETIME), '%Y') = '2010'
````

### `bird-mini-dev-mysql-672`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：68.72 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT u.Id) FROM users u JOIN posts p ON u.Id = p.OwnerUserId WHERE u.Location = 'United Kingdom' AND p.FavoriteCount >= 4;
````

Gold SQL：

````sql
SELECT
  COUNT(`T1`.`Id`)
FROM `users` AS `T1`
INNER JOIN `posts` AS `T2`
  ON `T1`.`Id` = `T2`.`OwnerUserId`
WHERE
  `T1`.`Location` = 'United Kingdom' AND `T2`.`FavoriteCount` >= 4
````

### `bird-mini-dev-mysql-685`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：70.99 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0","column_1"] |
| 行数 | 1 | 2 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT p.ViewCount AS total_views, u.DisplayName AS user_name FROM posts p INNER JOIN posthistory ph ON p.Id = ph.PostId INNER JOIN users u ON ph.UserId = u.Id WHERE ph.Text = 'Computer Game Datasets' ORDER BY ph.CreationDate DESC LIMIT 1;
````

Gold SQL：

````sql
SELECT
  `T2`.`ViewCount`,
  `T3`.`DisplayName`
FROM `postHistory` AS `T1`
INNER JOIN `posts` AS `T2`
  ON `T1`.`PostId` = `T2`.`Id`
INNER JOIN `users` AS `T3`
  ON `T2`.`LastEditorUserId` = `T3`.`Id`
WHERE
  `T1`.`Text` = 'Computer Game Datasets'
````

### `bird-mini-dev-mysql-798`

- 难度：medium
- 状态：failed
- 问题：result_mismatch:column_mismatch
- Runner 耗时：73.54 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 3 | 3 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT s.superhero_name, p.publisher_name FROM superhero s JOIN publisher p ON s.publisher_id = p.id WHERE s.superhero_name IN ('Hawkman', 'Karate Kid', 'Speedy');
````

Gold SQL：

````sql
SELECT
  `T2`.`publisher_name`
FROM `superhero` AS `T1`
INNER JOIN `publisher` AS `T2`
  ON `T1`.`publisher_id` = `T2`.`id`
WHERE
  `T1`.`superhero_name` IN ('Hawkman', 'Karate Kid', 'Speedy')
````

### `bird-mini-dev-mysql-930`

- 难度：easy
- 状态：failed
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：67.88 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 37 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT r.name FROM drivers d JOIN results res ON d.driverId = res.driverId JOIN races r ON res.raceId = r.raceId WHERE d.forename = 'Lewis' AND d.surname = 'Hamilton' AND res.`rank` IS NOT NULL ORDER BY res.`rank` ASC LIMIT 1;
````

Gold SQL：

````sql
SELECT
  `name`
FROM `races`
WHERE
  `raceId` IN (
    SELECT
      `raceId`
    FROM `results`
    WHERE
      `rank` = 1
      AND `driverId` = (
        SELECT
          `driverId`
        FROM `drivers`
        WHERE
          `forename` = 'Lewis' AND `surname` = 'Hamilton'
      )
  )
````

### `bird-mini-dev-mysql-988`

- 难度：hard
- 状态：failed
- 问题：result_mismatch:row_mismatch
- Runner 耗时：132.97 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0","column_1"] |
| 行数 | 3 | 3 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT d.driverId, CONCAT(d.forename, ' ', d.surname) AS full_name FROM drivers d INNER JOIN pitstops p ON d.driverId = p.driverId WHERE d.nationality = 'German' AND YEAR(d.dob) BETWEEN 1980 AND 1985 AND p.duration IS NOT NULL GROUP BY d.driverId, d.forename, d.surname ORDER BY SUM(CAST(p.duration AS DECIMAL(10,3))) / COUNT(p.duration) ASC LIMIT 3;
````

Gold SQL：

````sql
SELECT
  `T2`.`forename`,
  `T2`.`surname`
FROM `pitStops` AS `T1`
INNER JOIN `drivers` AS `T2`
  ON `T1`.`driverId` = `T2`.`driverId`
WHERE
  `T2`.`nationality` = 'German'
  AND DATE_FORMAT(CAST(`T2`.`dob` AS DATETIME), '%Y') BETWEEN '1980' AND '1985'
GROUP BY
  `T2`.`forename`,
  `T2`.`surname`
ORDER BY
  AVG(`T1`.`duration`)
LIMIT 3
````
