# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-p0p1-column-smoke-r2.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 11 |
| 失败 | 0 |
| Error | 0 |
| 原有 Pass Rate | 100.00% |
| Text2SQL 执行准确率 | 100.00% （11/11） |
| Pipeline 端到端成功率 | 100.00% |
| 累计 Runner 耗时 | 654.07 秒 |
| 平均每题耗时 | 59.46 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 23158.27 | 44696.26 | 49472.21 | 0 | — |
| `context_fanout` | 11 | 11 | 100.00% | 18621.79 | 33282.37 | 40877.67 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 4.11 | 6.18 | 7.31 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 62.52 | 442.19 | 750.06 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 9203.43 | 24762.99 | 28128.79 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 16.13 | 25.14 | 29.24 | 0 | — |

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
| `schema_gap` | 1 | 9.09% |
| `business_ambiguity` | 0 | 0.00% |
| `unsupported` | 0 | 0.00% |
| `model_uncertain` | 0 | 0.00% |

### Schema 重规划进展

| 进展类型 | 观测次数 |
|---|---:|
| `new_tables_only` | 0 |
| `new_columns_only` | 0 |
| `new_tables_and_columns` | 1 |
| `no_schema_progress` | 0 |
| `schema_fingerprint_repeated` | 0 |

### 列级 Schema 预算

| 指标 | 数量/比例 |
|---|---:|
| 检索命中列（观测累计） | 161 |
| 进入 Prompt 的保护列（观测累计） | 161 |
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
| easy | 7 | 7（100.00%） | 0（0.00%） | 63.64% |
| medium | 4 | 4（100.00%） | 0（0.00%） | 36.36% |
| **合计** | **11** | **11（100.00%）** | **0（0.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 45.98 | — |
| `bird-mini-dev-mysql-1149` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 67.90 | — |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 45.96 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 56.46 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 38.07 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 68.25 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 70.96 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 43.36 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 62.47 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 71.15 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 83.48 | — |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1025`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | match, team_attributes, team, league, player, player_attributes | match, team_attributes, team, league, player, player_attributes | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.match_api_id, match.away_team_api_id, match.away_player_2, match.home_team_api_id, match.away_player_Y1, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_X2, match.home_player_7, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_name, team.team_api_id, league.name | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.match_api_id, match.away_team_api_id, match.away_player_2, match.home_team_api_id, match.away_player_Y1, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_X2, match.home_player_7, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_name, team.team_api_id, league.name | — | — | — | match, team_attributes, team, league, player, player_attributes |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | match, team_attributes, team, league, player, player_attributes |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | patient, examination, laboratory | patient, examination, laboratory | patient.SEX, patient.Description, patient.Birthday, patient.Admission, examination.Thrombosis, laboratory.TAT2, laboratory.TAT, laboratory.Date, laboratory.UN, laboratory.PT, laboratory.APTT, laboratory.WBC, laboratory.T-CHO, laboratory.GOT | patient.SEX, patient.Description, patient.Birthday, patient.Admission, examination.Thrombosis, laboratory.TAT2, laboratory.TAT, laboratory.Date, laboratory.UN, laboratory.PT, laboratory.APTT, laboratory.WBC, laboratory.T-CHO, laboratory.GOT | — | — | — | patient, examination, laboratory |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | patient, examination, laboratory |

### `bird-mini-dev-mysql-1312`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | member, attendance, major, zip_code, budget, event | member, attendance, major, zip_code, budget, event | member.link_to_major, member.member_id, member.first_name, member.last_name, member.zip, attendance.link_to_member, attendance.link_to_event, major.major_id, major.major_name, zip_code.zip_code | member.link_to_major, member.member_id, member.first_name, member.last_name, member.zip, attendance.link_to_member, attendance.link_to_event, major.major_id, major.major_name, zip_code.zip_code | — | — | — | member, attendance, major, zip_code, budget, event |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | member, attendance, major, zip_code, budget, event |

### `bird-mini-dev-mysql-1471`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | customers, transactions_1k, yearmonth, products, gasstations | customers, transactions_1k, yearmonth, products, gasstations | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.Amount, transactions_1k.CardID, transactions_1k.ProductID, yearmonth.CustomerID, yearmonth.Consumption, products.ProductID, gasstations.Country | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.Amount, transactions_1k.CardID, transactions_1k.ProductID, yearmonth.CustomerID, yearmonth.Consumption, products.ProductID, gasstations.Country | — | — | — | customers, transactions_1k, yearmonth, products, gasstations |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | customers, transactions_1k, yearmonth, products, gasstations |

### `bird-mini-dev-mysql-195`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | bond, connected, atom, molecule | bond, connected, atom, molecule | bond.bond_type, bond.bond_id, connected.bond_id, connected.atom_id2, connected.atom_id, atom.atom_id | bond.bond_type, bond.bond_id, connected.bond_id, connected.atom_id2, connected.atom_id, atom.atom_id | — | — | — | bond, connected, atom, molecule |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | bond, connected, atom, molecule |

### `bird-mini-dev-mysql-340`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, sets, foreign_data, rulings, set_translations, legalities | cards, sets, foreign_data, rulings, set_translations, legalities | cards.cardKingdomFoilId, cards.scryfallId, cards.cardKingdomId, cards.scryfallOracleId, cards.scryfallIllustrationId, cards.tcgplayerProductId, cards.hasFoil, cards.mtgoFoilId, cards.hasNonFoil, cards.type, cards.text, cards.printings, cards.power, sets.type, foreign_data.type, foreign_data.text, rulings.text | cards.cardKingdomFoilId, cards.scryfallId, cards.cardKingdomId, cards.scryfallOracleId, cards.scryfallIllustrationId, cards.tcgplayerProductId, cards.hasFoil, cards.mtgoFoilId, cards.hasNonFoil, cards.type, cards.text, cards.printings, cards.power, sets.type, foreign_data.type, foreign_data.text, rulings.text | — | — | — | cards, sets, foreign_data, rulings, set_translations, legalities |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, sets, foreign_data, rulings, set_translations, legalities |

### `bird-mini-dev-mysql-5`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | frpm, satscores, schools | frpm, satscores, schools | satscores.AvgScrMath, satscores.NumTstTakr, satscores.AvgScrRead, satscores.AvgScrWrite, schools.NCESDist, schools.NCESSchool, schools.Virtual, schools.School | satscores.AvgScrMath, satscores.NumTstTakr, satscores.AvgScrRead, satscores.AvgScrWrite, schools.NCESDist, schools.NCESSchool, schools.Virtual, schools.School | — | — | — | frpm, satscores, schools |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | frpm, satscores, schools |

### `bird-mini-dev-mysql-531`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | users, comments, posts, posthistory, tags, badges | users, comments, posts, posthistory, tags, badges | users.Reputation, users.DownVotes, users.DisplayName, users.UpVotes, users.ProfileImageUrl, comments.UserDisplayName, comments.Score, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerDisplayName, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, posthistory.UserDisplayName | users.Reputation, users.DownVotes, users.DisplayName, users.UpVotes, users.ProfileImageUrl, comments.UserDisplayName, comments.Score, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerDisplayName, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, posthistory.UserDisplayName | — | — | — | users, comments, posts, posthistory, tags, badges |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | users, comments, posts, posthistory, tags, badges |

### `bird-mini-dev-mysql-717`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero.superhero_name, superhero.full_name, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, attribute.attribute_name | superhero.superhero_name, superhero.full_name, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, attribute.attribute_name | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | results, driverstandings, laptimes, drivers, qualifying, constructorstandings | results, driverstandings, laptimes, drivers, qualifying, constructorstandings | results.fastestLapTime, results.raceId, results.driverId, results.fastestLapSpeed, results.fastestLap, results.time, results.number, driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, laptimes.driverId, laptimes.raceId, laptimes.time, laptimes.lap, drivers.driverRef, drivers.driverId, drivers.number, qualifying.driverId, qualifying.qualifyId, qualifying.raceId, qualifying.number, constructorstandings.raceId | results.fastestLapTime, results.raceId, results.driverId, results.fastestLapSpeed, results.fastestLap, results.time, results.number, driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, laptimes.driverId, laptimes.raceId, laptimes.time, laptimes.lap, drivers.driverRef, drivers.driverId, drivers.number, qualifying.driverId, qualifying.qualifyId, qualifying.raceId, qualifying.number, constructorstandings.raceId | — | — | — | results, driverstandings, laptimes, drivers, qualifying, constructorstandings |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | results, driverstandings, laptimes, drivers, qualifying, constructorstandings |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, order, client, trans, loan, card | account, order, client, trans, loan, card | account.account_id, account.district_id, account.date, order.bank_to, order.account_id, order.account_to, order.order_id, client.client_id, client.district_id, trans.account_id, trans.trans_id, trans.account, trans.date, loan.account_id, loan.date, card.card_id, card.issued | account.account_id, account.district_id, account.date, order.bank_to, order.account_id, order.account_to, order.order_id, client.client_id, client.district_id, trans.account_id, trans.trans_id, trans.account, trans.date, loan.account_id, loan.date, card.card_id, card.issued | — | — | — | account, order, client, trans, loan, card |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, client, order, card, loan, trans, district | district | account.district_id, client.district_id, order.bank_to, order.k_symbol, order.account_id, loan.account_id, trans.k_symbol, district.district_id | account.district_id, client.district_id, order.bank_to, order.k_symbol, order.account_id, loan.account_id, trans.k_symbol, district.district_id | district.district_id, district.A10, district.A11, district.A12, district.A13, district.A14, district.A15, district.A16, district.A2, district.A3, district.A4, district.A5, district.A6, district.A7, district.A8, district.A9 | — | — | account, order, client, trans, loan, card, district |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, order, client, trans, loan, card, district |


## 失败详情

全部用例通过。
