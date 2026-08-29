# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-smoke-11`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-p0p1-column-smoke-r1.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 11 |
| 通过 | 10 |
| 失败 | 1 |
| Error | 0 |
| 原有 Pass Rate | 90.91% |
| Text2SQL 执行准确率 | 90.91% （10/11） |
| Pipeline 端到端成功率 | 90.91% |
| 累计 Runner 耗时 | 698.93 秒 |
| 平均每题耗时 | 63.54 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 11 | 11 | 100.00% | 25290.02 | 42178.15 | 51897.86 | 0 | — |
| `context_fanout` | 11 | 11 | 100.00% | 19109.54 | 54678.86 | 78370.95 | 0 | — |
| `database_context` | 11 | 11 | 100.00% | 4.09 | 4.60 | 4.89 | 0 | — |
| `execution` | 11 | 11 | 100.00% | 45.24 | 249.69 | 256.79 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 11 | 11 | 100.00% | 8077.54 | 24230.85 | 26709.28 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 11 | 11 | 100.00% | 15.68 | 21.40 | 21.79 | 0 | — |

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
| result_mismatch:row_mismatch | 1 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 1 | 9.09% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 0 | 0.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 0 | 0.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 历史 trace 中出现确定性探针（新方案仅记录可用性，不作为最终 SQL） |
| semantic mismatch | 1 | 9.09% | SQL 可执行但结果与 Gold 不等价 |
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
| 检索命中列（观测累计） | 139 |
| 进入 Prompt 的保护列（观测累计） | 139 |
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
| easy | 7 | 6（85.71%） | 1（14.29%） | 63.64% |
| medium | 4 | 4（100.00%） | 0（0.00%） | 36.36% |
| **合计** | **11** | **10（90.91%）** | **1（9.09%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1025` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 45.62 | — |
| `bird-mini-dev-mysql-1149` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 60.84 | — |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过（已生成 SQL） | retrieval technical failure; recovery=recovered; source=fallback | 通过 | 通过 | 106.65 | — |
| `bird-mini-dev-mysql-1471` | easy | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 51.22 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-195` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 41.40 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 77.96 | — |
| `bird-mini-dev-mysql-5` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 76.54 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 45.51 | — |
| `bird-mini-dev-mysql-717` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 56.73 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 58.89 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 77.57 | — |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | match, team_attributes, team, player_attributes, league, player | match, team_attributes, team, player_attributes, league, player | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.away_team_api_id, match.away_player_2, match.home_team_api_id, match.away_player_Y1, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_X2, match.home_player_7, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_name, player_attributes.player_api_id, league.name | match.away_team_goal, match.home_team_goal, match.league_id, match.home_player_Y1, match.away_player_1, match.away_team_api_id, match.away_player_2, match.home_team_api_id, match.away_player_Y1, match.away_player_Y2, match.away_player_X1, match.home_player_1, match.away_player_X2, match.home_player_7, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_fifa_api_id, team_attributes.team_api_id, team.team_long_name, team.team_fifa_api_id, team.team_short_name, player_attributes.player_api_id, league.name | — | — | — | match, team_attributes, team, player_attributes, league, player |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | match, team_attributes, team, player_attributes, league, player |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | patient, examination, laboratory | patient, examination, laboratory | patient.SEX, patient.Description, patient.Diagnosis, patient.Birthday, patient.Admission, examination.Diagnosis, examination.Thrombosis, laboratory.PT, laboratory.T-CHO, laboratory.FG, laboratory.APTT, laboratory.WBC, laboratory.GOT | patient.SEX, patient.Description, patient.Diagnosis, patient.Birthday, patient.Admission, examination.Diagnosis, examination.Thrombosis, laboratory.PT, laboratory.T-CHO, laboratory.FG, laboratory.APTT, laboratory.WBC, laboratory.GOT | — | — | — | patient, examination, laboratory |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | patient, examination, laboratory |

### `bird-mini-dev-mysql-1312`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：retrieval technical failure; recovery=recovered; source=fallback
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | fallback（推断） | empty_result | — | — | — | — | — | — | — | — | — |
| 6 | `schema_retrieval` | — | fallback | — | — | attendance, budget, event, expense, income, major, member, zip_code | attendance, budget, event, expense, income, major, member, zip_code | — | — | — | — | — | attendance, budget, event, expense, income, major, member, zip_code |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | attendance, budget, event, expense, income, major, member, zip_code |

### `bird-mini-dev-mysql-1471`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | customers, transactions_1k, yearmonth, products, gasstations | customers, transactions_1k, yearmonth, products, gasstations | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.Amount, transactions_1k.CardID, yearmonth.CustomerID, products.ProductID, gasstations.ChainID | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.Amount, transactions_1k.CardID, yearmonth.CustomerID, products.ProductID, gasstations.ChainID | — | — | — | customers, transactions_1k, yearmonth, products, gasstations |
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
| 5 | `schema_retrieval` | — | initial_schema | — | — | bond, atom, connected, molecule | bond, atom, connected, molecule | bond.bond_type, bond.bond_id, atom.atom_id, connected.bond_id, connected.atom_id2, connected.atom_id | bond.bond_type, bond.bond_id, atom.atom_id, connected.bond_id, connected.atom_id2, connected.atom_id | — | — | — | bond, atom, connected, molecule |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | bond, atom, connected, molecule |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, sets, rulings, set_translations, foreign_data, legalities | cards, sets, rulings, set_translations, foreign_data, legalities | cards.cardKingdomFoilId, cards.cardKingdomId, cards.scryfallId, cards.scryfallOracleId, cards.hasFoil, cards.scryfallIllustrationId, cards.hasNonFoil, cards.tcgplayerProductId, cards.mtgoFoilId, cards.text, sets.isFoilOnly, sets.isNonFoilOnly, rulings.text, foreign_data.text | cards.cardKingdomFoilId, cards.cardKingdomId, cards.scryfallId, cards.scryfallOracleId, cards.hasFoil, cards.scryfallIllustrationId, cards.hasNonFoil, cards.tcgplayerProductId, cards.mtgoFoilId, cards.text, sets.isFoilOnly, sets.isNonFoilOnly, rulings.text, foreign_data.text | — | — | — | cards, sets, rulings, set_translations, foreign_data, legalities |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, sets, rulings, set_translations, foreign_data, legalities |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | frpm, schools, satscores | frpm, schools, satscores | schools.Virtual, schools.NCESDist, schools.NCESSchool, schools.School, satscores.AvgScrMath, satscores.AvgScrRead, satscores.AvgScrWrite | schools.Virtual, schools.NCESDist, schools.NCESSchool, schools.School, satscores.AvgScrMath, satscores.AvgScrRead, satscores.AvgScrWrite | — | — | — | frpm, schools, satscores |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | frpm, schools, satscores |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | users, comments, posts, posthistory, tags, badges | users, comments, posts, posthistory, tags, badges | users.Reputation, users.DownVotes, users.DisplayName, users.UpVotes, users.ProfileImageUrl, comments.UserDisplayName, comments.Score, posts.OwnerDisplayName, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, posthistory.UserDisplayName | users.Reputation, users.DownVotes, users.DisplayName, users.UpVotes, users.ProfileImageUrl, comments.UserDisplayName, comments.Score, posts.OwnerDisplayName, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, posthistory.UserDisplayName | — | — | — | users, comments, posts, posthistory, tags, badges |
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
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero.superhero_name, superhero.full_name, superhero.hair_colour_id, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, attribute.attribute_name | superhero.superhero_name, superhero.full_name, superhero.hair_colour_id, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, attribute.attribute_name | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender |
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
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, laptimes, results, drivers, constructorstandings, qualifying | driverstandings, laptimes, results, drivers, constructorstandings, qualifying | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, laptimes.driverId, laptimes.raceId, laptimes.time, results.raceId, results.fastestLapTime, results.driverId, results.time, results.number, drivers.driverRef, drivers.driverId, drivers.code, drivers.number, constructorstandings.raceId, qualifying.driverId, qualifying.raceId, qualifying.number | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, laptimes.driverId, laptimes.raceId, laptimes.time, results.raceId, results.fastestLapTime, results.driverId, results.time, results.number, drivers.driverRef, drivers.driverId, drivers.code, drivers.number, constructorstandings.raceId, qualifying.driverId, qualifying.raceId, qualifying.number | — | — | — | driverstandings, laptimes, results, drivers, constructorstandings, qualifying |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, laptimes, results, drivers, constructorstandings, qualifying |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, order, disp, card, trans, client | account, order, disp, card, trans, client | account.account_id, account.district_id, order.account_id, order.account_to, order.bank_to, disp.client_id, disp.account_id, disp.disp_id, disp.type, card.card_id, card.disp_id, card.type, trans.account_id, trans.account, trans.type, client.district_id, client.client_id | account.account_id, account.district_id, order.account_id, order.account_to, order.bank_to, disp.client_id, disp.account_id, disp.disp_id, disp.type, card.card_id, card.disp_id, card.type, trans.account_id, trans.account, trans.type, client.district_id, client.client_id | — | — | — | account, order, disp, card, trans, client |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, client, disp, district, order, card | district | account.district_id, client.district_id, district.district_id, order.bank_to, order.k_symbol, card.card_id | account.district_id, client.district_id, district.district_id, order.bank_to, order.k_symbol, card.card_id | district.district_id, district.A10, district.A11, district.A12, district.A13, district.A14, district.A15, district.A16, district.A2, district.A3, district.A4, district.A5, district.A6, district.A7, district.A8, district.A9 | — | card, trans, order | account, disp, client, district, order, card |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, disp, client, district, order, card |


## 失败详情

### `bird-mini-dev-mysql-1471`

- 难度：easy
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：51.22 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(CASE WHEN Currency = 'EUR' THEN 1 END) * 1.0 / NULLIF(COUNT(CASE WHEN Currency = 'CZK' THEN 1 END), 0) AS ratio FROM customers
````

Gold SQL：

````sql
SELECT  CAST(SUM(CASE WHEN `Currency` = 'EUR' THEN 1 ELSE 0 END) AS DOUBLE) / SUM(CASE WHEN `Currency` = 'CZK' THEN 1 ELSE 0 END) FROM `customers`
````
