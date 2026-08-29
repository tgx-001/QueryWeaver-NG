# Text2SQL 评测报告

> Runner：`bird-mysql-v2-governance-observe-hy3-rel256`  
> 数据集：`bird-mini-dev-mysql-oracle-evidence-stratified-50`  
> 评测模式：`end_to_end`  
> JSON 源文件：`report-hy3-p0p1-column-r1.json`  

## 总体结果

| 指标 | 结果 |
|---|---:|
| 总用例 | 50 |
| 通过 | 31 |
| 失败 | 19 |
| Error | 0 |
| 原有 Pass Rate | 62.00% |
| Text2SQL 执行准确率 | 62.00% （31/50） |
| Pipeline 端到端成功率 | 62.00% |
| 累计 Runner 耗时 | 3271.24 秒 |
| 平均每题耗时 | 65.42 秒 |

指标说明：`Text2SQL 执行准确率`只判断 SQL 执行结果等价性；`Pipeline 端到端成功率`还包含 Relevancy、Schema、Analysis、Response 等完整链路。
阶段延迟仅统计 Trace 中的有效正数 `duration_ms`；缺失或非法值不进入分位数，但会通过覆盖率显示。超时/重试只依据 Trace 中明确提供的状态、错误码或计数，不会根据耗时阈值猜测。

## Gold Schema 召回覆盖

必要 Schema 的分母固定为报告中的全部用例；无法解析 Gold SQL、无法确定列归属 或 Trace 没有最终 Schema 证据的用例不会静默计为覆盖。

| 指标 | 数量/比例 |
|---|---:|
| Gold 可解析用例 | 50 |
| Gold SQL 解析失败 | 0 |
| Gold 列归属未知 | 0 |
| Gold/用例缺失 | 0 |
| Final Trace Schema 不可用 | 0 |
| 必要表完整召回率 | 49/50（98.00%） |
| 必要列完整召回率 | 48/50（96.00%） |
| 严格表+列召回率（主指标） | 48/50（96.00%） |

### SQL 通过/失败 × Schema 完整/不完整

`不完整/未知`合并展示所有非严格覆盖用例；解析或归属不可靠的用例归入该列。

| SQL 结果 \ Schema | 完整 | 不完整/未知 | 合计 |
|---|---:|---:|---:|
| 通过 | 30 | 1 | 31 |
| 失败 | 18 | 1 | 19 |
| 合计 | 48 | 2 | 50 |

### 逐题 Gold Schema 召回

| 用例 | Gold 所需表 | 缺失表 | Gold 所需列 | 缺失列 | 未知列归属 | Final Trace 表 | Final Trace 列 | 覆盖状态 |
|---|---|---|---|---|---|---|---|---|
| `bird-mini-dev-mysql-1002` | drivers、driverStandings、races | — | drivers.forename、drivers.surname、drivers.nationality、races.name、drivers.driverId、driverStandings.driverId、driverStandings.raceId、races.raceId、drivers.dob | — | — | driverstandings、results、drivers、qualifying、constructorresults、races、laptimes | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、results.constructorId、results.driverId、results.raceId、results.resultId、results.statusId、results.fastestLap、results.fastestLapSpeed、results.fastestLapTime、results.grid、results.laps、results.milliseconds、results.number、results.points、results.position、results.positionOrder、results.positionText、drivers.driverId、drivers.url、drivers.code、drivers.dob、drivers.driverRef、drivers.forename、drivers.nationality、drivers.number、drivers.surname …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1003` | results、races、status | status | results.driverId、results.raceId、races.raceId、results.statusId、status.statusId、races.name | status.statusId | — | driverstandings、constructorstandings、laptimes、results、races、constructorresults | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、constructorstandings.raceId、constructorstandings.constructorId、constructorstandings.constructorStandingsId、constructorstandings.points、constructorstandings.position、constructorstandings.positionText、constructorstandings.wins、laptimes.driverId、laptimes.raceId、laptimes.lap、laptimes.milliseconds、laptimes.position、laptimes.time、results.driverId、results.number、results.raceId、results.constructorId、results.resultId、results.statusId、results.fastestLap、results.fastestLapSpeed、results.fastestLapTime、results.grid、results.laps、results.milliseconds …（已截断） | `incomplete` （missing_tables） |
| `bird-mini-dev-mysql-1025` | Match、League | — | League.name、Match.league_id、League.id、Match.season、Match.home_team_goal、Match.away_team_goal | — | — | match、team_attributes、player_attributes、team、league、player | match.away_player_1、match.away_player_2、match.away_player_6、match.away_player_X1、match.away_player_X2、match.away_player_X6、match.away_player_Y1、match.away_player_Y2、match.away_player_Y6、match.away_team_api_id、match.away_team_goal、match.home_player_1、match.home_player_2、match.home_player_3、match.home_player_7、match.home_player_Y1、match.home_player_Y6、match.home_team_api_id、match.home_team_goal、match.league_id、match.match_api_id、match.season、match.id、match.away_player_10、match.away_player_11、match.away_player_3、match.away_player_4、match.away_player_5、match.away_player_7、match.away_player_8、match.away_player_9、match.away_player_X10 …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1036` | Team_Attributes、Team | — | Team.team_long_name、Team_Attributes.team_api_id、Team.team_api_id、Team_Attributes.buildUpPlayPassing、Team_Attributes.date、Team.id | — | — | team_attributes、team、match、player_attributes、league、player | team_attributes.buildUpPlayDribbling、team_attributes.buildUpPlayDribblingClass、team_attributes.buildUpPlayPassing、team_attributes.buildUpPlayPassingClass、team_attributes.buildUpPlaySpeed、team_attributes.buildUpPlaySpeedClass、team_attributes.date、team_attributes.team_api_id、team_attributes.team_fifa_api_id、team_attributes.id、team_attributes.buildUpPlayPositioningClass、team_attributes.chanceCreationCrossing、team_attributes.chanceCreationCrossingClass、team_attributes.chanceCreationPassing、team_attributes.chanceCreationPassingClass、team_attributes.chanceCreationPositioningClass、team_attributes.chanceCreationShooting、team_attributes.chanceCreationShootingClass、team_attributes.defenceAggression、team_attributes.defenceAggressionClass、team.team_fifa_api_id、team.team_long_name、team.team_short_name、 | `complete` （parsed） |
| `bird-mini-dev-mysql-1115` | Player、Player_Attributes | — | Player.player_fifa_api_id、Player_Attributes.player_fifa_api_id、Player_Attributes.date、Player_Attributes.overall_rating、Player.player_name | — | — | match、player、player_attributes、team_attributes、league、team | match.away_player_2、match.away_player_3、match.away_player_4、match.away_player_5、match.away_player_7、match.away_player_9、match.date、match.home_player_1、match.home_player_6、match.home_player_7、match.home_player_9、match.home_player_Y1、match.home_player_Y2、match.id、match.match_api_id、match.away_player_1、match.away_player_10、match.away_player_11、match.away_player_6、match.away_player_8、match.away_player_X1、match.away_player_X10、match.away_player_X11、match.away_player_X2、match.away_player_X3、player.player_api_id、player.player_fifa_api_id、player.player_name、player.id、player.birthday、player.height、player.weight …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-112` | district、client | — | district.A2、district.district_id、client.district_id、client.birth_date、client.gender | — | — | account、disp、client、district、card、order | account.district_id、account.account_id、account.date、account.frequency、disp.account_id、disp.client_id、disp.disp_id、disp.type、client.district_id、client.client_id、client.birth_date、client.gender、district.district_id、district.A10、district.A11、district.A12、district.A13、district.A14、district.A15、district.A16、district.A2、district.A3、district.A4、district.A5、district.A6、district.A7、district.A8、district.A9、card.disp_id、card.card_id、card.issued、card.type …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1149` | Patient | — | Patient.SEX、Patient.Admission | — | — | patient、examination、laboratory | patient.Birthday、patient.Description、patient.Diagnosis、patient.SEX、patient.ID、patient.Admission、examination.Diagnosis、examination.Thrombosis、examination.ID、examination.ANA、examination.KCT、examination.LAC、examination.RVVT、examination.Symptoms、laboratory.APTT、laboratory.FG、laboratory.GOT、laboratory.HGB、laboratory.PT、laboratory.T-CHO、laboratory.TAT2、laboratory.TP、laboratory.WBC、laboratory.Date、laboratory.ID、laboratory.ALB、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1157` | Patient、Examination | — | Patient.ID、Patient.SEX、Patient.Diagnosis、Examination.ID、Examination.Thrombosis | — | — | examination、laboratory、patient | examination.Diagnosis、examination.ID、examination.Symptoms、examination.Thrombosis、examination.ANA、examination.KCT、examination.LAC、examination.RVVT、laboratory.APTT、laboratory.Date、laboratory.ID、laboratory.PIC、laboratory.PLT、laboratory.RBC、laboratory.T-CHO、laboratory.UN、laboratory.WBC、laboratory.ALB、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.CRP、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-116` | loan、account、trans | — | loan.account_id、account.account_id、trans.account_id、loan.date、trans.balance、trans.date | — | — | account、loan、client、disp、order、trans | account.account_id、account.district_id、account.date、account.frequency、loan.account_id、loan.loan_id、loan.amount、loan.date、loan.duration、loan.payments、loan.status、client.client_id、client.district_id、client.birth_date、client.gender、disp.account_id、disp.client_id、disp.disp_id、disp.type、order.account_id、order.bank_to、order.order_id、order.account_to、order.amount、order.k_symbol、trans.account、trans.account_id、trans.balance、trans.trans_id、trans.amount、trans.bank、trans.date …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1189` | Examination | — | Examination.Thrombosis | — | — | examination、laboratory、patient | examination.ANA、examination.Thrombosis、examination.ID、examination.Diagnosis、examination.KCT、examination.LAC、examination.RVVT、examination.Symptoms、laboratory.APTT、laboratory.IGM、laboratory.PLT、laboratory.RBC、laboratory.T-BIL、laboratory.T-CHO、laboratory.UA、laboratory.Date、laboratory.ID、laboratory.ALB、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.CRP、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1235` | Patient、Laboratory | — | Patient.Diagnosis、Patient.ID、Laboratory.ID、Laboratory.RBC、Patient.Birthday | — | — | laboratory、examination、patient | laboratory.APTT、laboratory.CRP、laboratory.Date、laboratory.HCT、laboratory.HGB、laboratory.ID、laboratory.PIC、laboratory.PLT、laboratory.RBC、laboratory.RF、laboratory.TAT、laboratory.TAT2、laboratory.UN、laboratory.WBC、laboratory.ALB、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PT …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1242` | Patient、Laboratory | — | Patient.ID、Laboratory.ID、Laboratory.PLT、Laboratory.Date、Patient.Birthday | — | — | laboratory、examination、patient | laboratory.ALB、laboratory.APTT、laboratory.CRP、laboratory.Date、laboratory.ID、laboratory.PIC、laboratory.PLT、laboratory.RBC、laboratory.T-BIL、laboratory.T-CHO、laboratory.UN、laboratory.WBC、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT、laboratory.HGB、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PT、laboratory.RA …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1243` | Patient、Laboratory | — | Patient.ID、Laboratory.ID、Laboratory.PT、Patient.Birthday、Patient.SEX | — | — | laboratory、examination、patient | laboratory.APTT、laboratory.CRP、laboratory.PLT、laboratory.PT、laboratory.SSA、laboratory.T-BIL、laboratory.TAT、laboratory.TAT2、laboratory.Date、laboratory.ID、laboratory.ALB、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT、laboratory.HGB、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PIC、laboratory.RA、laboratory.RBC …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1256` | Patient、Laboratory | — | Patient.ID、Laboratory.ID、Patient.Description、Laboratory.CRP | — | — | laboratory、patient、examination | laboratory.ALB、laboratory.C3、laboratory.C4、laboratory.CPK、laboratory.CRE、laboratory.CRP、laboratory.ID、laboratory.RBC、laboratory.T-CHO、laboratory.TAT、laboratory.TAT2、laboratory.UN、laboratory.WBC、laboratory.Date、laboratory.ALP、laboratory.APTT、laboratory.CENTROMEA、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT、laboratory.HGB、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PIC、laboratory.PLT、laboratory.PT …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1265` | Patient、Laboratory | — | Patient.ID、Laboratory.ID、Laboratory.RNP、Patient.Admission | — | — | laboratory、examination、patient | laboratory.ALB、laboratory.APTT、laboratory.RBC、laboratory.RNP、laboratory.TAT、laboratory.TAT2、laboratory.Date、laboratory.ID、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.CRP、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GLU、laboratory.GOT、laboratory.GPT、laboratory.HCT、laboratory.HGB、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PIC、laboratory.PLT、laboratory.PT、laboratory.RA、laboratory.RF …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1281` | Patient、Laboratory | — | Patient.Birthday、Patient.ID、Laboratory.ID、Laboratory.GOT | — | — | laboratory、patient、examination | laboratory.ALB、laboratory.APTT、laboratory.Date、laboratory.GLU、laboratory.ID、laboratory.T-BIL、laboratory.T-CHO、laboratory.TAT、laboratory.TAT2、laboratory.TG、laboratory.UN、laboratory.ALP、laboratory.C3、laboratory.C4、laboratory.CENTROMEA、laboratory.CPK、laboratory.CRE、laboratory.CRP、laboratory.DNA、laboratory.DNA-II、laboratory.FG、laboratory.GOT、laboratory.GPT、laboratory.HCT、laboratory.HGB、laboratory.IGA、laboratory.IGG、laboratory.IGM、laboratory.LDH、laboratory.PIC、laboratory.PLT、laboratory.PT …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1312` | member、major | — | major.major_name、member.link_to_major、major.major_id、member.first_name、member.last_name | — | — | member、attendance、major、income、event、budget | member.link_to_major、member.member_id、member.zip、member.email、member.first_name、member.last_name、member.phone、member.position、member.t_shirt_size、attendance.link_to_event、attendance.link_to_member、major.major_id、major.major_name、major.college、major.department、income.income_id、income.link_to_member、income.amount、income.date_received、income.notes、income.source、event.event_name、event.event_id、event.event_date、event.location、event.notes、event.status、event.type、budget.budget_id、budget.link_to_event、budget.amount、budget.category …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1387` | event、budget、expense、member | — | member.first_name、member.last_name、event.event_id、budget.link_to_event、budget.budget_id、expense.link_to_budget、expense.link_to_member、member.member_id、event.event_name | — | — | budget、attendance、event、member、expense、income | budget.budget_id、budget.event_status、budget.link_to_event、budget.amount、budget.category、budget.remaining、budget.spent、attendance.link_to_event、attendance.link_to_member、event.event_date、event.event_id、event.event_name、event.location、event.notes、event.status、event.type、member.link_to_major、member.member_id、member.zip、member.email、member.first_name、member.last_name、member.phone、member.position、member.t_shirt_size、expense.expense_date、expense.expense_description、expense.expense_id、expense.link_to_budget、expense.link_to_member、expense.approved、expense.cost …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1389` | event、budget、expense | — | event.event_name、event.event_id、budget.link_to_event、budget.budget_id、expense.link_to_budget、expense.cost | — | — | budget、event、attendance、expense、member、income | budget.amount、budget.budget_id、budget.event_status、budget.link_to_event、budget.category、budget.remaining、budget.spent、event.event_date、event.event_id、event.event_name、event.location、event.notes、event.status、event.type、attendance.link_to_event、attendance.link_to_member、expense.cost、expense.expense_date、expense.expense_description、expense.expense_id、expense.link_to_budget、expense.link_to_member、expense.approved、member.link_to_major、member.member_id、member.zip、member.email、member.first_name、member.last_name、member.phone、member.position、member.t_shirt_size …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1390` | event、budget、expense | — | expense.cost、event.event_id、budget.link_to_event、budget.budget_id、expense.link_to_budget、event.event_name | — | — | budget、event、attendance、expense、member、income | budget.amount、budget.budget_id、budget.event_status、budget.link_to_event、budget.spent、budget.category、budget.remaining、event.event_date、event.event_id、event.event_name、event.location、event.notes、event.status、event.type、attendance.link_to_event、attendance.link_to_member、expense.cost、expense.expense_date、expense.expense_description、expense.expense_id、expense.link_to_budget、expense.link_to_member、expense.approved、member.link_to_major、member.member_id、member.zip、member.email、member.first_name、member.last_name、member.phone、member.position、member.t_shirt_size …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1394` | major、member | — | member.member_id、major.major_id、member.link_to_major、major.major_name | — | — | member、attendance、major、income、expense、event | member.link_to_major、member.member_id、member.zip、member.email、member.first_name、member.last_name、member.phone、member.position、member.t_shirt_size、attendance.link_to_member、attendance.link_to_event、major.major_id、major.college、major.department、major.major_name、income.link_to_member、income.income_id、income.amount、income.date_received、income.notes、income.source、expense.link_to_member、expense.expense_id、expense.link_to_budget、expense.approved、expense.cost、expense.expense_date、expense.expense_description、event.event_id、event.event_date、event.event_name、event.location …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-1471` | customers | — | customers.Currency | — | — | customers、transactions_1k、yearmonth、gasstations、products | customers.Currency、customers.CustomerID、customers.Segment、transactions_1k.Amount、transactions_1k.CardID、transactions_1k.CustomerID、transactions_1k.ProductID、transactions_1k.TransactionID、transactions_1k.Date、transactions_1k.GasStationID、transactions_1k.Price、transactions_1k.Time、yearmonth.Consumption、yearmonth.CustomerID、yearmonth.Date、gasstations.ChainID、gasstations.Country、gasstations.GasStationID、gasstations.Segment、products.ProductID、products.Description | `complete` （parsed） |
| `bird-mini-dev-mysql-1476` | customers、yearmonth | — | customers.CustomerID、yearmonth.CustomerID、yearmonth.Date、yearmonth.Consumption、customers.Currency | — | — | transactions_1k、gasstations、customers、yearmonth、products | transactions_1k.CustomerID、transactions_1k.GasStationID、transactions_1k.Price、transactions_1k.TransactionID、transactions_1k.Amount、transactions_1k.CardID、transactions_1k.Date、transactions_1k.ProductID、transactions_1k.Time、gasstations.GasStationID、gasstations.ChainID、gasstations.Country、gasstations.Segment、customers.Currency、customers.CustomerID、customers.Segment、yearmonth.Consumption、yearmonth.CustomerID、yearmonth.Date、products.ProductID、products.Description | `complete` （parsed） |
| `bird-mini-dev-mysql-1505` | yearmonth、customers | — | yearmonth.CustomerID、customers.CustomerID、customers.Currency、yearmonth.Consumption | — | — | transactions_1k、yearmonth、customers、gasstations、products | transactions_1k.Amount、transactions_1k.CardID、transactions_1k.CustomerID、transactions_1k.Date、transactions_1k.GasStationID、transactions_1k.ProductID、transactions_1k.TransactionID、transactions_1k.Price、transactions_1k.Time、yearmonth.Consumption、yearmonth.CustomerID、yearmonth.Date、customers.Currency、customers.CustomerID、customers.Segment、gasstations.ChainID、gasstations.Country、gasstations.GasStationID、gasstations.Segment、products.ProductID、products.Description | `complete` （parsed） |
| `bird-mini-dev-mysql-1506` | transactions_1k、gasstations、products | — | products.Description、transactions_1k.GasStationID、gasstations.GasStationID、transactions_1k.ProductID、products.ProductID、gasstations.Country | — | — | transactions_1k、gasstations、products、customers、yearmonth | transactions_1k.CardID、transactions_1k.GasStationID、transactions_1k.ProductID、transactions_1k.TransactionID、transactions_1k.Amount、transactions_1k.CustomerID、transactions_1k.Date、transactions_1k.Price、transactions_1k.Time、gasstations.ChainID、gasstations.Country、gasstations.GasStationID、gasstations.Segment、products.Description、products.ProductID、customers.Currency、customers.Segment、customers.CustomerID、yearmonth.CustomerID、yearmonth.Date、yearmonth.Consumption | `complete` （parsed） |
| `bird-mini-dev-mysql-1509` | transactions_1k、gasstations | — | transactions_1k.TransactionID、transactions_1k.GasStationID、gasstations.GasStationID、gasstations.Country、transactions_1k.Date | — | — | transactions_1k、gasstations、yearmonth、customers、products | transactions_1k.Amount、transactions_1k.CardID、transactions_1k.CustomerID、transactions_1k.Date、transactions_1k.GasStationID、transactions_1k.Time、transactions_1k.TransactionID、transactions_1k.Price、transactions_1k.ProductID、gasstations.ChainID、gasstations.Country、gasstations.GasStationID、gasstations.Segment、yearmonth.Consumption、yearmonth.Date、yearmonth.CustomerID、customers.Currency、customers.CustomerID、customers.Segment、products.ProductID、products.Description | `complete` （parsed） |
| `bird-mini-dev-mysql-1521` | transactions_1k、gasstations | — | transactions_1k.TransactionID、transactions_1k.GasStationID、gasstations.GasStationID、gasstations.Country、transactions_1k.Date、transactions_1k.Time | — | — | transactions_1k、gasstations、customers、yearmonth、products | transactions_1k.Amount、transactions_1k.CardID、transactions_1k.CustomerID、transactions_1k.Date、transactions_1k.GasStationID、transactions_1k.Time、transactions_1k.TransactionID、transactions_1k.Price、transactions_1k.ProductID、gasstations.ChainID、gasstations.Country、gasstations.GasStationID、gasstations.Segment、customers.Currency、customers.CustomerID、customers.Segment、yearmonth.CustomerID、yearmonth.Date、yearmonth.Consumption、products.ProductID、products.Description | `complete` （parsed） |
| `bird-mini-dev-mysql-195` | bond | — | bond.bond_type、bond.bond_id | — | — | bond、atom、connected、molecule | bond.bond_id、bond.bond_type、bond.molecule_id、atom.atom_id、atom.molecule_id、atom.element、connected.atom_id、connected.atom_id2、connected.bond_id、molecule.molecule_id、molecule.label | `complete` （parsed） |
| `bird-mini-dev-mysql-282` | atom、molecule | — | atom.atom_id、atom.element、atom.molecule_id、molecule.label、molecule.molecule_id | — | — | atom、molecule、connected、bond | atom.atom_id、atom.element、atom.molecule_id、molecule.label、molecule.molecule_id、connected.atom_id、connected.atom_id2、connected.bond_id、bond.molecule_id、bond.bond_id、bond.bond_type | `complete` （parsed） |
| `bird-mini-dev-mysql-340` | cards | — | cards.id、cards.cardKingdomFoilId、cards.cardKingdomId | — | — | cards、sets、rulings、foreign_data、set_translations、legalities | cards.availability、cards.cardKingdomFoilId、cards.cardKingdomId、cards.faceConvertedManaCost、cards.hasFoil、cards.hasNonFoil、cards.mtgoFoilId、cards.power、cards.scryfallId、cards.scryfallIllustrationId、cards.scryfallOracleId、cards.tcgplayerProductId、cards.id、cards.uuid、cards.artist、cards.asciiName、cards.borderColor、cards.colorIdentity、cards.colorIndicator、cards.colors、cards.convertedManaCost、cards.duelDeck、cards.edhrecRank、cards.faceName、cards.flavorName、cards.flavorText、cards.frameEffects、cards.frameVersion、sets.isFoilOnly、sets.isNonFoilOnly、sets.code、sets.id …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-402` | cards | — | cards.id、cards.isTextless、cards.isStorySpotlight | — | — | cards、foreign_data、sets、rulings、set_translations、legalities | cards.cardKingdomFoilId、cards.cardKingdomId、cards.colorIndicator、cards.duelDeck、cards.isReprint、cards.isStorySpotlight、cards.isTextless、cards.mtgArenaId、cards.scryfallId、cards.text、cards.id、cards.uuid、cards.artist、cards.asciiName、cards.availability、cards.borderColor、cards.colorIdentity、cards.colors、cards.convertedManaCost、cards.edhrecRank、cards.faceConvertedManaCost、cards.faceName、cards.flavorName、cards.flavorText、cards.frameEffects、cards.frameVersion、cards.hand、cards.hasAlternativeDeckLimit、cards.isPromo、foreign_data.text、foreign_data.id、foreign_data.flavorText …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-472` | sets、set_translations | — | sets.id、set_translations.setCode、sets.code、sets.block、set_translations.language、set_translations.translation | — | — | cards、sets、set_translations、foreign_data、rulings、legalities | cards.cardKingdomFoilId、cards.cardKingdomId、cards.colorIndicator、cards.faceConvertedManaCost、cards.keywords、cards.mtgArenaId、cards.originalReleaseDate、cards.scryfallId、cards.scryfallIllustrationId、cards.setCode、cards.tcgplayerProductId、cards.text、cards.id、cards.uuid、cards.artist、cards.asciiName、cards.availability、cards.borderColor、cards.colorIdentity、cards.colors、cards.convertedManaCost、cards.duelDeck、cards.edhrecRank、cards.faceName、cards.flavorName、cards.flavorText、cards.frameEffects、sets.baseSetSize、sets.block、sets.tcgplayerGroupId、sets.totalSetSize、sets.code …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-480` | cards、foreign_data | — | foreign_data.flavorText、foreign_data.uuid、cards.uuid、cards.name、foreign_data.language | cards.name | — | cards、set_translations、foreign_data、sets、rulings、legalities | cards.cardKingdomFoilId、cards.cardKingdomId、cards.colorIndicator、cards.flavorName、cards.flavorText、cards.keywords、cards.mtgArenaId、cards.originalReleaseDate、cards.scryfallId、cards.scryfallIllustrationId、cards.scryfallOracleId、cards.tcgplayerProductId、cards.text、cards.id、cards.uuid、cards.artist、cards.asciiName、cards.availability、cards.borderColor、cards.colorIdentity、cards.colors、cards.convertedManaCost、cards.duelDeck、cards.edhrecRank、cards.faceConvertedManaCost、cards.faceName、cards.frameEffects、cards.frameVersion、cards.hand、set_translations.language、set_translations.translation、set_translations.id …（已截断） | `incomplete` （missing_columns） |
| `bird-mini-dev-mysql-5` | satscores、schools | — | schools.School、satscores.cds、schools.CDSCode、schools.Virtual、satscores.AvgScrMath | — | — | frpm、satscores、schools | frpm.CDSCode、frpm.IRC、satscores.AvgScrMath、satscores.AvgScrRead、satscores.AvgScrWrite、satscores.cds、satscores.cname、satscores.dname、satscores.enroll12、satscores.NumGE1500、satscores.NumTstTakr、satscores.rtype、satscores.sname、schools.NCESDist、schools.NCESSchool、schools.School、schools.Virtual、schools.CDSCode、schools.AdmEmail1、schools.AdmEmail2、schools.AdmEmail3、schools.AdmFName1、schools.AdmFName2、schools.AdmFName3、schools.AdmLName1、schools.AdmLName2、schools.AdmLName3、schools.Charter、schools.CharterNum、schools.City、schools.ClosedDate、schools.County …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-531` | users | — | users.DisplayName、users.Reputation | — | — | users、posts、comments、posthistory、tags、badges | users.DisplayName、users.DownVotes、users.ProfileImageUrl、users.Reputation、users.Id、users.AboutMe、users.AccountId、users.Age、users.CreationDate、users.LastAccessDate、users.Location、users.UpVotes、users.Views、users.WebsiteUrl、posts.AcceptedAnswerId、posts.CommentCount、posts.CommunityOwnedDate、posts.FavoriteCount、posts.LastEditorDisplayName、posts.OwnerDisplayName、posts.OwnerUserId、posts.Score、posts.Id、posts.LastEditorUserId、posts.ParentId、posts.AnswerCount、posts.Body、posts.ClosedDate、posts.CreaionDate、posts.LasActivityDate、posts.LastEditDate、posts.PostTypeId …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-571` | votes、posts | — | votes.UserId、posts.OwnerUserId、votes.Id、posts.Id | — | — | votes、users、posts、comments、posthistory、tags | votes.PostId、votes.UserId、votes.VoteTypeId、votes.Id、votes.BountyAmount、votes.CreationDate、users.AccountId、users.DownVotes、users.UpVotes、users.Id、users.AboutMe、users.Age、users.CreationDate、users.DisplayName、users.LastAccessDate、users.Location、users.ProfileImageUrl、users.Reputation、users.Views、users.WebsiteUrl、posts.CommentCount、posts.FavoriteCount、posts.LastEditorUserId、posts.OwnerUserId、posts.Id、posts.ParentId、posts.AcceptedAnswerId、posts.AnswerCount、posts.Body、posts.ClosedDate、posts.CommunityOwnedDate、posts.CreaionDate …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-584` | posts、postHistory | — | postHistory.Comment、posts.Id、postHistory.PostId、posts.Title | — | — | posts、posthistory、tags、comments、postlinks、users | posts.AcceptedAnswerId、posts.Body、posts.CommentCount、posts.LastEditDate、posts.LastEditorDisplayName、posts.LastEditorUserId、posts.OwnerUserId、posts.Title、posts.Id、posts.ParentId、posts.AnswerCount、posts.ClosedDate、posts.CommunityOwnedDate、posts.CreaionDate、posts.FavoriteCount、posts.LasActivityDate、posts.OwnerDisplayName、posts.PostTypeId、posts.Score、posts.Tags、posts.ViewCount、posthistory.Comment、posthistory.PostId、posthistory.RevisionGUID、posthistory.Text、posthistory.Id、posthistory.UserId、posthistory.CreationDate、posthistory.PostHistoryTypeId、posthistory.UserDisplayName、tags.ExcerptPostId、tags.WikiPostId …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-665` | postLinks、posts | — | postLinks.PostId、posts.Id、postLinks.Id、posts.AnswerCount、postLinks.CreationDate | — | — | tags、posts、postlinks、posthistory、comments、votes | tags.WikiPostId、tags.ExcerptPostId、tags.Id、tags.Count、tags.TagName、posts.AcceptedAnswerId、posts.AnswerCount、posts.CommentCount、posts.CommunityOwnedDate、posts.FavoriteCount、posts.PostTypeId、posts.Id、posts.LastEditorUserId、posts.OwnerUserId、posts.ParentId、posts.Body、posts.ClosedDate、posts.CreaionDate、posts.LasActivityDate、posts.LastEditDate、posts.LastEditorDisplayName、posts.OwnerDisplayName、posts.Score、posts.Tags、posts.Title、posts.ViewCount、postlinks.LinkTypeId、postlinks.PostId、postlinks.RelatedPostId、postlinks.Id、postlinks.CreationDate、posthistory.PostHistoryTypeId …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-672` | users、posts | — | users.Id、posts.OwnerUserId、users.Location、posts.FavoriteCount | — | — | posts、comments、users、posthistory、votes、tags | posts.CommentCount、posts.FavoriteCount、posts.LastEditorUserId、posts.OwnerDisplayName、posts.OwnerUserId、posts.ViewCount、posts.Id、posts.ParentId、posts.AcceptedAnswerId、posts.AnswerCount、posts.Body、posts.ClosedDate、posts.CommunityOwnedDate、posts.CreaionDate、posts.LasActivityDate、posts.LastEditDate、posts.LastEditorDisplayName、posts.PostTypeId、posts.Score、posts.Tags、posts.Title、comments.PostId、comments.UserDisplayName、comments.UserId、comments.Id、comments.CreationDate、comments.Score、comments.Text、users.DownVotes、users.Location、users.ProfileImageUrl、users.UpVotes …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-685` | postHistory、posts、users | — | posts.ViewCount、users.DisplayName、postHistory.PostId、posts.Id、posts.LastEditorUserId、users.Id、postHistory.Text | — | — | posts、comments、posthistory、users、tags、votes | posts.AcceptedAnswerId、posts.AnswerCount、posts.CommentCount、posts.FavoriteCount、posts.LastEditDate、posts.LastEditorDisplayName、posts.LastEditorUserId、posts.OwnerDisplayName、posts.OwnerUserId、posts.Tags、posts.Title、posts.ViewCount、posts.Id、posts.ParentId、posts.Body、posts.ClosedDate、posts.CommunityOwnedDate、posts.CreaionDate、posts.LasActivityDate、posts.PostTypeId、posts.Score、comments.PostId、comments.Text、comments.UserDisplayName、comments.Id、comments.UserId、comments.CreationDate、comments.Score、posthistory.PostHistoryTypeId、posthistory.Text、posthistory.UserDisplayName、posthistory.Id …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-717` | superhero、hero_power、superpower | — | superpower.power_name、superhero.id、hero_power.hero_id、hero_power.power_id、superpower.id、superhero.superhero_name | — | — | superhero、superpower、hero_power、hero_attribute、attribute、gender | superhero.full_name、superhero.hair_colour_id、superhero.superhero_name、superhero.alignment_id、superhero.eye_colour_id、superhero.gender_id、superhero.id、superhero.publisher_id、superhero.race_id、superhero.skin_colour_id、superhero.height_cm、superhero.weight_kg、superpower.power_name、superpower.id、hero_power.hero_id、hero_power.power_id、hero_attribute.attribute_id、hero_attribute.hero_id、hero_attribute.attribute_value、attribute.attribute_name、attribute.id、gender.id、gender.gender | `complete` （parsed） |
| `bird-mini-dev-mysql-733` | superhero、publisher、colour | — | superhero.id、superhero.publisher_id、publisher.id、superhero.eye_colour_id、colour.id、publisher.publisher_name、colour.colour | — | — | superhero、hero_power、hero_attribute、superpower、publisher、colour | superhero.alignment_id、superhero.eye_colour_id、superhero.gender_id、superhero.hair_colour_id、superhero.height_cm、superhero.publisher_id、superhero.skin_colour_id、superhero.superhero_name、superhero.id、superhero.race_id、superhero.full_name、superhero.weight_kg、hero_power.hero_id、hero_power.power_id、hero_attribute.hero_id、hero_attribute.attribute_id、hero_attribute.attribute_value、superpower.power_name、superpower.id、publisher.publisher_name、publisher.id、colour.colour、colour.id | `complete` （parsed） |
| `bird-mini-dev-mysql-769` | superhero、hero_attribute、attribute、publisher | — | superhero.superhero_name、superhero.id、hero_attribute.hero_id、attribute.id、hero_attribute.attribute_id、publisher.id、superhero.publisher_id、hero_attribute.attribute_value、publisher.publisher_name、attribute.attribute_name | — | — | superhero、hero_power、hero_attribute、superpower、attribute、publisher | superhero.full_name、superhero.publisher_id、superhero.superhero_name、superhero.alignment_id、superhero.eye_colour_id、superhero.gender_id、superhero.hair_colour_id、superhero.id、superhero.race_id、superhero.skin_colour_id、superhero.height_cm、superhero.weight_kg、hero_power.hero_id、hero_power.power_id、hero_attribute.attribute_id、hero_attribute.attribute_value、hero_attribute.hero_id、superpower.power_name、superpower.id、attribute.attribute_name、attribute.id、publisher.publisher_name、publisher.id | `complete` （parsed） |
| `bird-mini-dev-mysql-798` | superhero、publisher | — | publisher.publisher_name、superhero.publisher_id、publisher.id、superhero.superhero_name | — | — | superhero、hero_power、hero_attribute、publisher、superpower、alignment | superhero.full_name、superhero.hair_colour_id、superhero.publisher_id、superhero.superhero_name、superhero.alignment_id、superhero.eye_colour_id、superhero.gender_id、superhero.id、superhero.race_id、superhero.skin_colour_id、superhero.height_cm、superhero.weight_kg、hero_power.hero_id、hero_power.power_id、hero_attribute.hero_id、hero_attribute.attribute_id、hero_attribute.attribute_value、publisher.publisher_name、publisher.id、superpower.power_name、superpower.id、alignment.id、alignment.alignment | `complete` （parsed） |
| `bird-mini-dev-mysql-846` | qualifying、drivers | — | drivers.driverRef、drivers.driverId、qualifying.driverId、qualifying.raceId、qualifying.q1 | — | — | driverstandings、results、laptimes、drivers、constructorstandings、qualifying | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、results.driverId、results.fastestLap、results.fastestLapTime、results.laps、results.number、results.raceId、results.time、results.constructorId、results.resultId、results.statusId、results.fastestLapSpeed、results.grid、results.milliseconds、results.points、results.position、results.positionOrder、results.positionText、results.rank、laptimes.driverId、laptimes.raceId、laptimes.time、laptimes.lap、laptimes.milliseconds、laptimes.position、drivers.driverId …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-857` | circuits、races | — | circuits.lat、circuits.lng、races.circuitID、circuits.circuitId、races.name | — | — | driverstandings、constructorstandings、circuits、races、results、laptimes | driverstandings.position、driverstandings.raceId、driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.points、driverstandings.positionText、driverstandings.wins、constructorstandings.position、constructorstandings.raceId、constructorstandings.constructorId、constructorstandings.constructorStandingsId、constructorstandings.points、constructorstandings.positionText、constructorstandings.wins、circuits.circuitId、circuits.circuitRef、circuits.lat、circuits.lng、circuits.location、circuits.url、circuits.alt、circuits.country、circuits.name、races.circuitId、races.raceId、races.url、races.year、races.date、races.name、races.round、races.time、results.laps …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-872` | qualifying、drivers | — | drivers.code、drivers.driverId、qualifying.driverId、qualifying.raceId、qualifying.q3 | — | — | driverstandings、results、laptimes、constructorstandings、qualifying、drivers | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、results.driverId、results.fastestLap、results.fastestLapSpeed、results.fastestLapTime、results.number、results.raceId、results.time、results.constructorId、results.resultId、results.statusId、results.grid、results.laps、results.milliseconds、results.points、results.position、results.positionOrder、results.positionText、results.rank、laptimes.driverId、laptimes.lap、laptimes.raceId、laptimes.time、laptimes.milliseconds、laptimes.position、constructorstandings.raceId …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-89` | district、account | — | account.account_id、district.district_id、account.district_id、district.A3、account.frequency | — | — | account、trans、client、district、order、card | account.district_id、account.account_id、account.date、account.frequency、trans.account_id、trans.trans_id、trans.account、trans.amount、trans.balance、trans.bank、trans.date、trans.k_symbol、trans.operation、trans.type、client.district_id、client.client_id、client.birth_date、client.gender、district.district_id、district.A10、district.A11、district.A12、district.A13、district.A14、district.A15、district.A16、district.A2、district.A3、district.A4、district.A5、district.A6、district.A7 …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-930` | races、results、drivers | — | races.name、races.raceId、results.raceId、results.rank、results.driverId、drivers.driverId、drivers.forename、drivers.surname | — | — | driverstandings、constructorstandings、results、laptimes、constructorresults、races、drivers | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、constructorstandings.constructorId、constructorstandings.constructorStandingsId、constructorstandings.raceId、constructorstandings.points、constructorstandings.position、constructorstandings.positionText、constructorstandings.wins、results.driverId、results.constructorId、results.raceId、results.resultId、results.statusId、results.fastestLap、results.fastestLapSpeed、results.fastestLapTime、results.grid、results.laps、results.milliseconds、results.number、results.points、results.position、results.positionOrder、results.positionText、results.rank、results.time …（已截断） | `complete` （parsed） |
| `bird-mini-dev-mysql-988` | pitStops、drivers | — | drivers.forename、drivers.surname、pitStops.driverId、drivers.driverId、drivers.nationality、pitStops.duration、drivers.dob | — | — | driverstandings、drivers、laptimes、results、pitstops、constructorstandings | driverstandings.driverId、driverstandings.driverStandingsId、driverstandings.raceId、driverstandings.points、driverstandings.position、driverstandings.positionText、driverstandings.wins、drivers.driverId、drivers.nationality、drivers.url、drivers.code、drivers.dob、drivers.driverRef、drivers.forename、drivers.number、drivers.surname、laptimes.driverId、laptimes.time、laptimes.lap、laptimes.raceId、laptimes.milliseconds、laptimes.position、results.driverId、results.fastestLap、results.fastestLapSpeed、results.fastestLapTime、results.laps、results.time、results.constructorId、results.raceId、results.resultId、results.statusId …（已截断） | `complete` （parsed） |

## 阶段延迟

| Stage | 有效观测数 | 覆盖题数 | 覆盖率 | P50（ms） | P95（ms） | Max（ms） | 超时数 | 重试数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `analysis` | 50 | 50 | 100.00% | 29339.85 | 71356.07 | 143373.73 | 0 | — |
| `analysis_fallback` | 0 | 0 | 0.00% | — | — | — | 0 | 2 |
| `context_fanout` | 50 | 50 | 100.00% | 18394.97 | 26816.84 | 66646.34 | 0 | — |
| `database_context` | 50 | 50 | 100.00% | 3.94 | 5.68 | 6.31 | 0 | — |
| `error` | 0 | 0 | 0.00% | — | — | — | 1 | — |
| `execution` | 49 | 49 | 98.00% | 55.10 | 203.59 | 846.63 | 0 | — |
| `governance` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `memory` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `relevancy` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `response` | 49 | 49 | 98.00% | 7386.36 | 21593.29 | 39366.48 | 0 | — |
| `schema_reexploration` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `schema_retrieval` | 0 | 0 | 0.00% | — | — | — | 0 | — |
| `sql_governance` | 49 | 49 | 98.00% | 10.83 | 17.66 | 21.17 | 0 | — |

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
| missing_final_sql | 2 |
| pipeline_error | 1 |
| result_mismatch:column_mismatch | 2 |
| result_mismatch:row_count_mismatch | 6 |
| result_mismatch:row_mismatch | 9 |
| unexpected_followup | 1 |

## Trace 诊断分布

以下为逐题 trace 中显式观测到的原因；一个用例可能同时命中多个类别，因此各行数量不一定加总为总用例数。

| 原因类别 | 用例数 | 占全部用例 | 说明 |
|---|---:|---:|---|
| retrieval technical failure | 0 | 0.00% | 向量/图/Provider/超时或补充检索技术故障 |
| retrieval quality/convergence failure | 1 | 2.00% | 召回不足、无新增表或重规划未收敛 |
| analysis or structured-output failure | 2 | 4.00% | Analysis、结构化输出或格式校验失败 |
| deterministic probe | 0 | 0.00% | 历史 trace 中出现确定性探针（新方案仅记录可用性，不作为最终 SQL） |
| semantic mismatch | 17 | 34.00% | SQL 可执行但结果与 Gold 不等价 |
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
| `no_schema_progress` | 1 |
| `schema_fingerprint_repeated` | 0 |
| `neighbor_no_schema_progress` | 1 |

### Analysis 不可转换原因

| 原因 | 用例数 | 占全部用例 |
|---|---:|---:|
| `schema_gap` | 6 | 12.00% |
| `business_ambiguity` | 0 | 0.00% |
| `unsupported` | 0 | 0.00% |
| `model_uncertain` | 0 | 0.00% |

### Schema 重规划进展

| 进展类型 | 观测次数 |
|---|---:|
| `new_tables_only` | 0 |
| `new_columns_only` | 2 |
| `new_tables_and_columns` | 6 |
| `no_schema_progress` | 1 |
| `schema_fingerprint_repeated` | 0 |

### 列级 Schema 预算

| 指标 | 数量/比例 |
|---|---:|
| 检索命中列（观测累计） | 805 |
| 进入 Prompt 的保护列（观测累计） | 805 |
| 因硬预算丢弃的保护列（观测累计） | 0 |
| 保护列进入 Prompt 比例 | 100.00% |

### 探针兜底验收

| 指标 | 数量 |
|---|---:|
| 诊断探针可用（不作为最终 SQL） | 2 |
| 最终探针 SQL 数量（验收目标 0） | 0 |

## 难度与通过情况

通过/不通过以用例最终端到端 `passed` 判定为准；括号内为该难度档内占比。

| 难度 | 总题数 | 通过（档内占比） | 不通过（档内占比） | 占全部用例 |
|---|---:|---:|---:|---:|
| easy | 15 | 13（86.67%） | 2（13.33%） | 30.00% |
| medium | 25 | 13（52.00%） | 12（48.00%） | 50.00% |
| hard | 10 | 5（50.00%） | 5（50.00%） | 20.00% |
| **合计** | **50** | **31（62.00%）** | **19（38.00%）** | **100.00%** |

## 逐题结果

| 用例 | 难度 | 状态 | Pipeline outcome | Trace diagnosis | Text2SQL | 端到端 | 耗时（秒） | 问题 |
|---|---|---|---|---|---|---|---:|---|
| `bird-mini-dev-mysql-1002` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema, rewrite_retrieval | 失败 | 失败 | 127.43 | result_mismatch:column_mismatch |
| `bird-mini-dev-mysql-1003` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 41.80 | — |
| `bird-mini-dev-mysql-1025` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 53.99 | — |
| `bird-mini-dev-mysql-1036` | hard | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 80.61 | — |
| `bird-mini-dev-mysql-1115` | hard | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 78.18 | — |
| `bird-mini-dev-mysql-112` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 76.47 | — |
| `bird-mini-dev-mysql-1149` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 61.40 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1157` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 49.16 | — |
| `bird-mini-dev-mysql-116` | hard | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema, rewrite_retrieval | 失败 | 失败 | 108.15 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1189` | hard | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 84.20 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1235` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 88.78 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1242` | hard | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 55.79 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1243` | hard | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 71.02 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1256` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 54.32 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1265` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 41.62 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1281` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 66.93 | — |
| `bird-mini-dev-mysql-1312` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 38.08 | — |
| `bird-mini-dev-mysql-1387` | medium | failed | 失败（未生成 SQL） | analysis or structured-output failure; reason=no_schema_progress, neighbor_no_schema_progress; source=initial_schema, rewrite_retrieval, neighbor, fallback | 失败 | 失败 | 63.65 | missing_final_sql, unexpected_followup |
| `bird-mini-dev-mysql-1389` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 51.76 | — |
| `bird-mini-dev-mysql-1390` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 54.36 | — |
| `bird-mini-dev-mysql-1394` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 30.38 | — |
| `bird-mini-dev-mysql-1471` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 49.83 | — |
| `bird-mini-dev-mysql-1476` | hard | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 52.67 | — |
| `bird-mini-dev-mysql-1505` | easy | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 74.59 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-1506` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 55.98 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-1509` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 51.40 | — |
| `bird-mini-dev-mysql-1521` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 55.26 | — |
| `bird-mini-dev-mysql-195` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 36.62 | — |
| `bird-mini-dev-mysql-282` | hard | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 46.91 | — |
| `bird-mini-dev-mysql-340` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 111.08 | — |
| `bird-mini-dev-mysql-402` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema, rewrite_retrieval | 失败 | 失败 | 114.39 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-472` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 59.33 | — |
| `bird-mini-dev-mysql-480` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 51.86 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-5` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 62.85 | — |
| `bird-mini-dev-mysql-531` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 37.23 | — |
| `bird-mini-dev-mysql-571` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 66.09 | — |
| `bird-mini-dev-mysql-584` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 90.38 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-665` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 58.21 | — |
| `bird-mini-dev-mysql-672` | medium | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 57.41 | result_mismatch:row_mismatch |
| `bird-mini-dev-mysql-685` | medium | failed | 失败（未生成 SQL） | analysis or structured-output failure; source=initial_schema, fallback | 失败 | 失败 | 170.27 | missing_final_sql, pipeline_error |
| `bird-mini-dev-mysql-717` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 41.44 | — |
| `bird-mini-dev-mysql-733` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 45.44 | — |
| `bird-mini-dev-mysql-769` | hard | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 51.72 | — |
| `bird-mini-dev-mysql-798` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 46.65 | — |
| `bird-mini-dev-mysql-846` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 56.39 | — |
| `bird-mini-dev-mysql-857` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 50.00 | — |
| `bird-mini-dev-mysql-872` | easy | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema | 通过 | 通过 | 58.37 | — |
| `bird-mini-dev-mysql-89` | medium | passed | 通过（已生成 SQL） | no trace diagnosis; source=initial_schema, rewrite_retrieval | 通过 | 通过 | 69.85 | — |
| `bird-mini-dev-mysql-930` | easy | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema, rewrite_retrieval | 失败 | 失败 | 89.03 | result_mismatch:row_count_mismatch |
| `bird-mini-dev-mysql-988` | hard | failed | 失败（已生成 SQL） | semantic mismatch; source=initial_schema | 失败 | 失败 | 81.92 | result_mismatch:column_mismatch |

## 逐题 Trace 诊断

### `bird-mini-dev-mysql-1002`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, laptimes, results, constructorstandings, drivers, qualifying | driverstandings, laptimes, results, constructorstandings, drivers, qualifying | driverstandings.driverId, driverstandings.raceId, laptimes.driverId, laptimes.raceId, results.driverId, results.raceId, constructorstandings.raceId, drivers.driverId, drivers.nationality, qualifying.driverId, qualifying.raceId | driverstandings.driverId, driverstandings.raceId, laptimes.driverId, laptimes.raceId, results.driverId, results.raceId, constructorstandings.raceId, drivers.driverId, drivers.nationality, qualifying.driverId, qualifying.raceId | — | — | — | driverstandings, laptimes, results, constructorstandings, drivers, qualifying |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | driverstandings, results, constructorstandings, laptimes, qualifying, drivers, constructorresults | constructorresults | driverstandings.raceId, results.raceId, constructorstandings.raceId, laptimes.raceId, qualifying.raceId, constructorresults.raceId | driverstandings.raceId, results.raceId, constructorstandings.raceId, laptimes.raceId, qualifying.raceId, constructorresults.raceId | constructorresults.raceId, constructorresults.constructorId, constructorresults.constructorResultsId, constructorresults.points, constructorresults.status | — | — | driverstandings, laptimes, results, constructorstandings, drivers, qualifying, constructorresults |
| 7 | `schema_reexploration` | 2 | rewrite_retrieval | schema_gap | new_tables_and_columns | driverstandings, results, laptimes, constructorstandings, constructorresults, drivers, qualifying, races | races | driverstandings.raceId, results.raceId, laptimes.raceId, constructorstandings.raceId, constructorresults.raceId, qualifying.raceId | driverstandings.raceId, results.raceId, laptimes.raceId, constructorstandings.raceId, constructorresults.raceId, qualifying.raceId | races.circuitId, races.raceId, races.url, races.year, races.date, races.name, races.round, races.time | — | — | driverstandings, laptimes, results, constructorstandings, drivers, qualifying, constructorresults, races |
| 8 | `schema_reexploration` | 3 | rewrite_retrieval | schema_gap | new_columns_only | driverstandings, races, results, drivers, qualifying, constructorresults, laptimes | — | — | — | results.milliseconds, results.number, results.points, results.position, results.positionOrder, results.positionText, drivers.nationality, drivers.number, drivers.surname, qualifying.q3 | — | constructorstandings, laptimes | driverstandings, results, drivers, qualifying, constructorresults, races, laptimes |
| 9 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, results, drivers, qualifying, constructorresults, races, laptimes |

### `bird-mini-dev-mysql-1003`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, constructorstandings, laptimes, results, races, constructorresults | driverstandings, constructorstandings, laptimes, results, races, constructorresults | driverstandings.raceId, driverstandings.driverStandingsId, driverstandings.driverId, constructorstandings.raceId, laptimes.raceId, laptimes.driverId, results.raceId, results.driverId, results.number, constructorresults.raceId, constructorresults.status | driverstandings.raceId, driverstandings.driverStandingsId, driverstandings.driverId, constructorstandings.raceId, laptimes.raceId, laptimes.driverId, results.raceId, results.driverId, results.number, constructorresults.raceId, constructorresults.status | — | — | — | driverstandings, constructorstandings, laptimes, results, races, constructorresults |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, constructorstandings, laptimes, results, races, constructorresults |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | match, team_attributes, player_attributes, team, league, player | match, team_attributes, player_attributes, team, league, player | match.away_team_goal, match.home_team_goal, match.league_id, match.away_player_1, match.away_team_api_id, match.home_player_Y1, match.away_player_2, match.home_player_1, match.away_player_X1, match.home_player_7, match.match_api_id, match.away_player_X2, match.home_player_3, match.away_player_Y1, match.away_player_Y2, match.home_player_2, match.home_team_api_id, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_api_id, team_attributes.team_fifa_api_id, player_attributes.player_api_id, team.team_long_name, team.team_short_n | match.away_team_goal, match.home_team_goal, match.league_id, match.away_player_1, match.away_team_api_id, match.home_player_Y1, match.away_player_2, match.home_player_1, match.away_player_X1, match.home_player_7, match.match_api_id, match.away_player_X2, match.home_player_3, match.away_player_Y1, match.away_player_Y2, match.home_player_2, match.home_team_api_id, match.away_player_6, match.away_player_X6, match.away_player_Y6, match.home_player_Y6, match.season, team_attributes.team_api_id, team_attributes.team_fifa_api_id, player_attributes.player_api_id, team.team_long_name, team.team_short_n | — | — | — | match, team_attributes, player_attributes, team, league, player |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | match, team_attributes, player_attributes, team, league, player |

### `bird-mini-dev-mysql-1036`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | team_attributes, team, match, player_attributes, league, player | team_attributes, team, match, player_attributes, league, player | team_attributes.buildUpPlayPassing, team_attributes.buildUpPlayPassingClass, team_attributes.buildUpPlayDribbling, team_attributes.team_fifa_api_id, team_attributes.buildUpPlaySpeed, team_attributes.buildUpPlayDribblingClass, team_attributes.team_api_id, team_attributes.buildUpPlaySpeedClass, team_attributes.date, team.team_long_name, team.team_short_name, team.team_fifa_api_id, match.home_player_Y2, match.home_player_Y1, match.away_player_Y2, match.home_team_api_id, match.away_team_api_id, match.date, player_attributes.attacking_work_rate, player_attributes.date | team_attributes.buildUpPlayPassing, team_attributes.buildUpPlayPassingClass, team_attributes.buildUpPlayDribbling, team_attributes.team_fifa_api_id, team_attributes.buildUpPlaySpeed, team_attributes.buildUpPlayDribblingClass, team_attributes.team_api_id, team_attributes.buildUpPlaySpeedClass, team_attributes.date, team.team_long_name, team.team_short_name, team.team_fifa_api_id, match.home_player_Y2, match.home_player_Y1, match.away_player_Y2, match.home_team_api_id, match.away_team_api_id, match.date, player_attributes.attacking_work_rate, player_attributes.date | — | — | — | team_attributes, team, match, player_attributes, league, player |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | team_attributes, team, match, player_attributes, league, player |

### `bird-mini-dev-mysql-1115`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | match, player, player_attributes, team_attributes, league, team | match, player, player_attributes, team_attributes, league, team | match.home_player_Y1, match.home_player_Y2, match.home_player_9, match.home_player_7, match.home_player_1, match.home_player_6, match.away_player_3, match.away_player_9, match.away_player_5, match.away_player_7, match.away_player_2, match.away_player_4, match.date, player.player_api_id, player.player_name, player.player_fifa_api_id, player_attributes.overall_rating, player_attributes.player_api_id, player_attributes.player_fifa_api_id, player_attributes.date, team_attributes.date | match.home_player_Y1, match.home_player_Y2, match.home_player_9, match.home_player_7, match.home_player_1, match.home_player_6, match.away_player_3, match.away_player_9, match.away_player_5, match.away_player_7, match.away_player_2, match.away_player_4, match.date, player.player_api_id, player.player_name, player.player_fifa_api_id, player_attributes.overall_rating, player_attributes.player_api_id, player_attributes.player_fifa_api_id, player_attributes.date, team_attributes.date | — | — | — | match, player, player_attributes, team_attributes, league, team |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | match, player, player_attributes, team_attributes, league, team |

### `bird-mini-dev-mysql-112`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, disp, client, order, loan, trans | account, disp, client, order, loan, trans | account.district_id, account.date, account.account_id, disp.client_id, disp.account_id, client.client_id, client.district_id, client.gender, client.birth_date, order.account_id, order.account_to, order.bank_to, loan.account_id, loan.date, trans.account_id, trans.date, trans.account | account.district_id, account.date, account.account_id, disp.client_id, disp.account_id, client.client_id, client.district_id, client.gender, client.birth_date, order.account_id, order.account_to, order.bank_to, loan.account_id, loan.date, trans.account_id, trans.date, trans.account | — | — | — | account, disp, client, order, loan, trans |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, client, disp, district, card, order | district, card | account.district_id, client.district_id, district.district_id, card.disp_id, order.bank_to, order.k_symbol | account.district_id, client.district_id, district.district_id, card.disp_id, order.bank_to, order.k_symbol | district.district_id, district.A10, district.A11, district.A12, district.A13, district.A14, district.A15, district.A16, district.A2, district.A3, district.A4, district.A5, district.A6, district.A7, district.A8, district.A9, card.disp_id, card.card_id, card.issued, card.type | — | order, loan, trans | account, disp, client, district, card, order |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, disp, client, district, card, order |

### `bird-mini-dev-mysql-1149`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | patient, examination, laboratory | patient, examination, laboratory | patient.SEX, patient.Description, patient.Birthday, patient.Diagnosis, examination.Diagnosis, examination.Thrombosis, laboratory.PT, laboratory.TAT2, laboratory.HGB, laboratory.FG, laboratory.TP, laboratory.APTT, laboratory.WBC, laboratory.T-CHO, laboratory.GOT | patient.SEX, patient.Description, patient.Birthday, patient.Diagnosis, examination.Diagnosis, examination.Thrombosis, laboratory.PT, laboratory.TAT2, laboratory.HGB, laboratory.FG, laboratory.TP, laboratory.APTT, laboratory.WBC, laboratory.T-CHO, laboratory.GOT | — | — | — | patient, examination, laboratory |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | patient, examination, laboratory |

### `bird-mini-dev-mysql-1157`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | examination, laboratory, patient | examination, laboratory, patient | examination.Thrombosis, examination.Diagnosis, examination.ID, examination.Symptoms, laboratory.UN, laboratory.APTT, laboratory.ID, laboratory.PLT, laboratory.Date, laboratory.PIC, laboratory.RBC, laboratory.T-CHO, laboratory.WBC, patient.SEX, patient.Diagnosis, patient.ID, patient.Birthday | examination.Thrombosis, examination.Diagnosis, examination.ID, examination.Symptoms, laboratory.UN, laboratory.APTT, laboratory.ID, laboratory.PLT, laboratory.Date, laboratory.PIC, laboratory.RBC, laboratory.T-CHO, laboratory.WBC, patient.SEX, patient.Diagnosis, patient.ID, patient.Birthday | — | — | — | examination, laboratory, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | examination, laboratory, patient |

### `bird-mini-dev-mysql-116`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, loan, order, client, card, disp | account, loan, order, client, card, disp | account.account_id, account.date, loan.loan_id, loan.account_id, loan.date, order.bank_to, order.account_id, order.account_to, client.client_id, card.issued, disp.client_id, disp.account_id | account.account_id, account.date, loan.loan_id, loan.account_id, loan.date, order.bank_to, order.account_id, order.account_to, client.client_id, card.issued, disp.client_id, disp.account_id | — | — | — | account, loan, order, client, card, disp |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, loan, disp, client, order, trans | trans | account.account_id, loan.account_id, disp.account_id, order.bank_to, order.account_id, trans.account_id, trans.account, trans.balance | account.account_id, loan.account_id, disp.account_id, order.bank_to, order.account_id, trans.account_id, trans.account, trans.balance | trans.account, trans.account_id, trans.balance, trans.trans_id, trans.amount, trans.bank, trans.date, trans.k_symbol, trans.operation, trans.type | — | card, order | account, loan, client, disp, order, trans |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, loan, client, disp, order, trans |

### `bird-mini-dev-mysql-1189`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | examination, laboratory, patient | examination, laboratory, patient | examination.Thrombosis, examination.ANA, laboratory.APTT, laboratory.PLT, laboratory.T-CHO, laboratory.RBC, laboratory.UA, laboratory.IGM, laboratory.T-BIL | examination.Thrombosis, examination.ANA, laboratory.APTT, laboratory.PLT, laboratory.T-CHO, laboratory.RBC, laboratory.UA, laboratory.IGM, laboratory.T-BIL | — | — | — | examination, laboratory, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | examination, laboratory, patient |

### `bird-mini-dev-mysql-1235`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, examination, patient | laboratory, examination, patient | laboratory.RBC, laboratory.UN, laboratory.HCT, laboratory.ID, laboratory.APTT, laboratory.HGB, laboratory.TAT, laboratory.CRP, laboratory.WBC, laboratory.PIC, laboratory.RF, laboratory.Date, laboratory.TAT2, laboratory.PLT, examination.Diagnosis, examination.ID, examination.ANA, patient.Birthday, patient.Diagnosis, patient.ID, patient.Description | laboratory.RBC, laboratory.UN, laboratory.HCT, laboratory.ID, laboratory.APTT, laboratory.HGB, laboratory.TAT, laboratory.CRP, laboratory.WBC, laboratory.PIC, laboratory.RF, laboratory.Date, laboratory.TAT2, laboratory.PLT, examination.Diagnosis, examination.ID, examination.ANA, patient.Birthday, patient.Diagnosis, patient.ID, patient.Description | — | — | — | laboratory, examination, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, examination, patient |

### `bird-mini-dev-mysql-1242`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, examination, patient | laboratory, examination, patient | laboratory.PLT, laboratory.UN, laboratory.APTT, laboratory.ID, laboratory.T-BIL, laboratory.T-CHO, laboratory.CRP, laboratory.Date, laboratory.RBC, laboratory.PIC, laboratory.ALB, laboratory.WBC, examination.ID, examination.ANA, examination.Thrombosis, patient.Birthday, patient.Description, patient.ID, patient.SEX | laboratory.PLT, laboratory.UN, laboratory.APTT, laboratory.ID, laboratory.T-BIL, laboratory.T-CHO, laboratory.CRP, laboratory.Date, laboratory.RBC, laboratory.PIC, laboratory.ALB, laboratory.WBC, examination.ID, examination.ANA, examination.Thrombosis, patient.Birthday, patient.Description, patient.ID, patient.SEX | — | — | — | laboratory, examination, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, examination, patient |

### `bird-mini-dev-mysql-1243`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, examination, patient | laboratory, examination, patient | laboratory.APTT, laboratory.PT, laboratory.PLT, laboratory.TAT2, laboratory.T-BIL, laboratory.TAT, laboratory.SSA, laboratory.CRP, examination.Thrombosis, patient.SEX, patient.Birthday, patient.Description, patient.Admission | laboratory.APTT, laboratory.PT, laboratory.PLT, laboratory.TAT2, laboratory.T-BIL, laboratory.TAT, laboratory.SSA, laboratory.CRP, examination.Thrombosis, patient.SEX, patient.Birthday, patient.Description, patient.Admission | — | — | — | laboratory, examination, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, examination, patient |

### `bird-mini-dev-mysql-1256`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, patient, examination | laboratory, patient, examination | laboratory.CRP, laboratory.UN, laboratory.CRE, laboratory.TAT2, laboratory.ID, laboratory.C3, laboratory.ALB, laboratory.C4, laboratory.TAT, laboratory.CPK, laboratory.T-CHO, laboratory.WBC, laboratory.RBC, patient.SEX, patient.ID, patient.Description, examination.ID | laboratory.CRP, laboratory.UN, laboratory.CRE, laboratory.TAT2, laboratory.ID, laboratory.C3, laboratory.ALB, laboratory.C4, laboratory.TAT, laboratory.CPK, laboratory.T-CHO, laboratory.WBC, laboratory.RBC, patient.SEX, patient.ID, patient.Description, examination.ID | — | — | — | laboratory, patient, examination |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, patient, examination |

### `bird-mini-dev-mysql-1265`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, examination, patient | laboratory, examination, patient | laboratory.RNP, laboratory.RBC, laboratory.TAT2, laboratory.ALB, laboratory.TAT, laboratory.APTT, examination.ANA, patient.Admission, patient.Description | laboratory.RNP, laboratory.RBC, laboratory.TAT2, laboratory.ALB, laboratory.TAT, laboratory.APTT, examination.ANA, patient.Admission, patient.Description | — | — | — | laboratory, examination, patient |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, examination, patient |

### `bird-mini-dev-mysql-1281`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | laboratory, patient, examination | laboratory, patient, examination | laboratory.T-BIL, laboratory.UN, laboratory.Date, laboratory.ALB, laboratory.T-CHO, laboratory.APTT, laboratory.GLU, laboratory.ID, laboratory.TAT2, laboratory.TG, laboratory.TAT, patient.Birthday, patient.Description, patient.ID, examination.ID | laboratory.T-BIL, laboratory.UN, laboratory.Date, laboratory.ALB, laboratory.T-CHO, laboratory.APTT, laboratory.GLU, laboratory.ID, laboratory.TAT2, laboratory.TG, laboratory.TAT, patient.Birthday, patient.Description, patient.ID, examination.ID | — | — | — | laboratory, patient, examination |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | laboratory, patient, examination |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | member, attendance, major, income, event, budget | member, attendance, major, income, event, budget | member.link_to_major, member.member_id, attendance.link_to_member, attendance.link_to_event, major.major_id, major.major_name, income.link_to_member, income.income_id, event.event_name | member.link_to_major, member.member_id, attendance.link_to_member, attendance.link_to_event, major.major_id, major.major_name, income.link_to_member, income.income_id, event.event_name | — | — | — | member, attendance, major, income, event, budget |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | member, attendance, major, income, event, budget |

### `bird-mini-dev-mysql-1387`

- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; reason=no_schema_progress, neighbor_no_schema_progress; source=initial_schema, rewrite_retrieval, neighbor, fallback
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：failed，尝试次数：2，失败码：Best-effort SQL fallback response failed validation
- 诊断探针可用（不执行/不作为最终 SQL）：通过

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | budget, attendance, event, member, expense, income | budget, attendance, event, member, expense, income | budget.budget_id, budget.event_status, budget.link_to_event, attendance.link_to_member, attendance.link_to_event, event.event_name, event.event_id, event.event_date, member.member_id, member.link_to_major, expense.link_to_budget, expense.expense_id, expense.expense_description, expense.link_to_member, expense.expense_date, income.income_id | budget.budget_id, budget.event_status, budget.link_to_event, attendance.link_to_member, attendance.link_to_event, event.event_name, event.event_id, event.event_date, member.member_id, member.link_to_major, expense.link_to_budget, expense.expense_id, expense.expense_description, expense.link_to_member, expense.expense_date, income.income_id | — | — | — | budget, attendance, event, member, expense, income |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | no_schema_progress | — | budget, expense, member, income, event, attendance | — | budget.budget_id, expense.link_to_budget, expense.link_to_member, expense.expense_id, expense.expense_description, expense.expense_date, member.member_id, income.link_to_member | budget.budget_id, expense.link_to_budget, expense.link_to_member, expense.expense_id, expense.expense_description, expense.expense_date, member.member_id, income.link_to_member | — | — | — | budget, attendance, event, member, expense, income |
| 7 | `schema_reexploration` | 1 | neighbor | neighbor_no_schema_progress | — | budget, expense, member, income, event, attendance | — | budget.budget_id, expense.link_to_budget, expense.link_to_member, expense.expense_id, expense.expense_description, expense.expense_date, member.member_id, income.link_to_member | budget.budget_id, expense.link_to_budget, expense.link_to_member, expense.expense_id, expense.expense_description, expense.expense_date, member.member_id, income.link_to_member | — | — | — | budget, attendance, event, member, expense, income |
| 9 | `analysis` | — | — | neighbor_no_schema_progress | — | — | — | — | — | — | — | — | budget, attendance, event, member, expense, income |

### `bird-mini-dev-mysql-1389`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | budget, event, attendance, expense, member, income | budget, event, attendance, expense, member, income | budget.link_to_event, budget.budget_id, budget.event_status, budget.amount, event.event_name, event.event_id, event.event_date, attendance.link_to_event, expense.expense_description, expense.expense_id, expense.expense_date, expense.cost, expense.link_to_budget, income.amount | budget.link_to_event, budget.budget_id, budget.event_status, budget.amount, event.event_name, event.event_id, event.event_date, attendance.link_to_event, expense.expense_description, expense.expense_id, expense.expense_date, expense.cost, expense.link_to_budget, income.amount | — | — | — | budget, event, attendance, expense, member, income |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | budget, event, attendance, expense, member, income |

### `bird-mini-dev-mysql-1390`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | budget, event, attendance, expense, member, income | budget, event, attendance, expense, member, income | budget.budget_id, budget.event_status, budget.link_to_event, budget.amount, budget.spent, event.event_name, event.event_id, event.event_date, attendance.link_to_event, expense.link_to_budget, expense.expense_id, expense.expense_description, expense.expense_date, expense.cost, income.amount | budget.budget_id, budget.event_status, budget.link_to_event, budget.amount, budget.spent, event.event_name, event.event_id, event.event_date, attendance.link_to_event, expense.link_to_budget, expense.expense_id, expense.expense_description, expense.expense_date, expense.cost, income.amount | — | — | — | budget, event, attendance, expense, member, income |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | budget, event, attendance, expense, member, income |

### `bird-mini-dev-mysql-1394`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | member, attendance, major, income, expense, event | member, attendance, major, income, expense, event | member.link_to_major, member.member_id, attendance.link_to_member, major.major_id, income.link_to_member, expense.link_to_member | member.link_to_major, member.member_id, attendance.link_to_member, major.major_id, income.link_to_member, expense.link_to_member | — | — | — | member, attendance, major, income, expense, event |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | member, attendance, major, income, expense, event |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | customers, transactions_1k, yearmonth, gasstations, products | customers, transactions_1k, yearmonth, gasstations, products | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.ProductID, yearmonth.CustomerID, yearmonth.Consumption, gasstations.ChainID, gasstations.Country, products.ProductID | customers.Currency, customers.CustomerID, transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.ProductID, yearmonth.CustomerID, yearmonth.Consumption, gasstations.ChainID, gasstations.Country, products.ProductID | — | — | — | customers, transactions_1k, yearmonth, gasstations, products |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | customers, transactions_1k, yearmonth, gasstations, products |

### `bird-mini-dev-mysql-1476`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | transactions_1k, gasstations, customers, yearmonth, products | transactions_1k, gasstations, customers, yearmonth, products | transactions_1k.GasStationID, transactions_1k.Price, transactions_1k.CustomerID, gasstations.GasStationID, customers.Currency, yearmonth.Consumption | transactions_1k.GasStationID, transactions_1k.Price, transactions_1k.CustomerID, gasstations.GasStationID, customers.Currency, yearmonth.Consumption | — | — | — | transactions_1k, gasstations, customers, yearmonth, products |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | transactions_1k, gasstations, customers, yearmonth, products |

### `bird-mini-dev-mysql-1505`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | transactions_1k, yearmonth, customers, gasstations, products | transactions_1k, yearmonth, customers, gasstations, products | transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.GasStationID, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.ProductID, transactions_1k.Date, yearmonth.Consumption, yearmonth.CustomerID, yearmonth.Date, customers.Currency, customers.CustomerID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, products.ProductID | transactions_1k.CustomerID, transactions_1k.TransactionID, transactions_1k.GasStationID, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.ProductID, transactions_1k.Date, yearmonth.Consumption, yearmonth.CustomerID, yearmonth.Date, customers.Currency, customers.CustomerID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, products.ProductID | — | — | — | transactions_1k, yearmonth, customers, gasstations, products |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | transactions_1k, yearmonth, customers, gasstations, products |

### `bird-mini-dev-mysql-1506`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | transactions_1k, gasstations, products, customers, yearmonth | transactions_1k, gasstations, products, customers, yearmonth | transactions_1k.GasStationID, transactions_1k.TransactionID, transactions_1k.ProductID, transactions_1k.CardID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, products.Description, products.ProductID, customers.Currency, customers.Segment | transactions_1k.GasStationID, transactions_1k.TransactionID, transactions_1k.ProductID, transactions_1k.CardID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, products.Description, products.ProductID, customers.Currency, customers.Segment | — | — | — | transactions_1k, gasstations, products, customers, yearmonth |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | transactions_1k, gasstations, products, customers, yearmonth |

### `bird-mini-dev-mysql-1509`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | transactions_1k, gasstations, yearmonth, customers, products | transactions_1k, gasstations, yearmonth, customers, products | transactions_1k.GasStationID, transactions_1k.Date, transactions_1k.TransactionID, transactions_1k.Time, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.CustomerID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, yearmonth.Date, yearmonth.Consumption, customers.Currency | transactions_1k.GasStationID, transactions_1k.Date, transactions_1k.TransactionID, transactions_1k.Time, transactions_1k.CardID, transactions_1k.Amount, transactions_1k.CustomerID, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, yearmonth.Date, yearmonth.Consumption, customers.Currency | — | — | — | transactions_1k, gasstations, yearmonth, customers, products |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | transactions_1k, gasstations, yearmonth, customers, products |

### `bird-mini-dev-mysql-1521`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | transactions_1k, gasstations, customers, yearmonth, products | transactions_1k, gasstations, customers, yearmonth, products | transactions_1k.GasStationID, transactions_1k.TransactionID, transactions_1k.Date, transactions_1k.Time, transactions_1k.CardID, transactions_1k.CustomerID, transactions_1k.Amount, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, customers.Currency, yearmonth.Date, yearmonth.CustomerID | transactions_1k.GasStationID, transactions_1k.TransactionID, transactions_1k.Date, transactions_1k.Time, transactions_1k.CardID, transactions_1k.CustomerID, transactions_1k.Amount, gasstations.GasStationID, gasstations.Country, gasstations.ChainID, customers.Currency, yearmonth.Date, yearmonth.CustomerID | — | — | — | transactions_1k, gasstations, customers, yearmonth, products |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | transactions_1k, gasstations, customers, yearmonth, products |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | bond, atom, connected, molecule | bond, atom, connected, molecule | bond.bond_type, bond.bond_id, atom.atom_id, connected.bond_id, connected.atom_id, connected.atom_id2 | bond.bond_type, bond.bond_id, atom.atom_id, connected.bond_id, connected.atom_id, connected.atom_id2 | — | — | — | bond, atom, connected, molecule |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | bond, atom, connected, molecule |

### `bird-mini-dev-mysql-282`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | atom, molecule, connected, bond | atom, molecule, connected, bond | atom.molecule_id, atom.atom_id, atom.element, molecule.molecule_id, molecule.label, connected.atom_id, connected.atom_id2, bond.molecule_id | atom.molecule_id, atom.atom_id, atom.element, molecule.molecule_id, molecule.label, connected.atom_id, connected.atom_id2, bond.molecule_id | — | — | — | atom, molecule, connected, bond |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | atom, molecule, connected, bond |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, sets, rulings, foreign_data, set_translations, legalities | cards, sets, rulings, foreign_data, set_translations, legalities | cards.hasFoil, cards.cardKingdomId, cards.scryfallIllustrationId, cards.cardKingdomFoilId, cards.tcgplayerProductId, cards.scryfallId, cards.faceConvertedManaCost, cards.hasNonFoil, cards.scryfallOracleId, cards.mtgoFoilId, cards.power, cards.availability, sets.isFoilOnly, sets.isNonFoilOnly, legalities.status | cards.hasFoil, cards.cardKingdomId, cards.scryfallIllustrationId, cards.cardKingdomFoilId, cards.tcgplayerProductId, cards.scryfallId, cards.faceConvertedManaCost, cards.hasNonFoil, cards.scryfallOracleId, cards.mtgoFoilId, cards.power, cards.availability, sets.isFoilOnly, sets.isNonFoilOnly, legalities.status | — | — | — | cards, sets, rulings, foreign_data, set_translations, legalities |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, sets, rulings, foreign_data, set_translations, legalities |

### `bird-mini-dev-mysql-402`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, foreign_data, sets, rulings, set_translations, legalities | cards, foreign_data, sets, rulings, set_translations, legalities | cards.isStorySpotlight, cards.cardKingdomId, cards.cardKingdomFoilId, cards.scryfallId, cards.duelDeck, cards.scryfallIllustrationId, cards.tcgplayerProductId, cards.text, cards.scryfallOracleId, cards.isPromo, foreign_data.text, rulings.text | cards.isStorySpotlight, cards.cardKingdomId, cards.cardKingdomFoilId, cards.scryfallId, cards.duelDeck, cards.scryfallIllustrationId, cards.tcgplayerProductId, cards.text, cards.scryfallOracleId, cards.isPromo, foreign_data.text, rulings.text | — | — | — | cards, foreign_data, sets, rulings, set_translations, legalities |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_columns_only | cards, legalities, sets, set_translations, foreign_data, rulings | — | cards.isStorySpotlight, cards.isTextless, cards.cardKingdomId, cards.cardKingdomFoilId, cards.colorIndicator, cards.scryfallId, cards.mtgArenaId, cards.duelDeck, cards.isReprint, cards.text, legalities.status, foreign_data.text, rulings.text | cards.isStorySpotlight, cards.isTextless, cards.cardKingdomId, cards.cardKingdomFoilId, cards.colorIndicator, cards.scryfallId, cards.mtgArenaId, cards.duelDeck, cards.isReprint, cards.text, legalities.status, foreign_data.text, rulings.text | cards.isReprint, cards.isTextless, cards.mtgArenaId, cards.hasAlternativeDeckLimit | — | — | cards, foreign_data, sets, rulings, set_translations, legalities |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, foreign_data, sets, rulings, set_translations, legalities |

### `bird-mini-dev-mysql-472`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, sets, set_translations, foreign_data, rulings, legalities | cards, sets, set_translations, foreign_data, rulings, legalities | cards.cardKingdomId, cards.cardKingdomFoilId, cards.scryfallId, cards.tcgplayerProductId, cards.mtgArenaId, cards.colorIndicator, cards.originalReleaseDate, cards.scryfallIllustrationId, cards.keywords, cards.setCode, cards.faceConvertedManaCost, cards.text, sets.totalSetSize, sets.tcgplayerGroupId, sets.baseSetSize, sets.block, set_translations.translation, set_translations.language, set_translations.setCode, foreign_data.language, foreign_data.text, rulings.text | cards.cardKingdomId, cards.cardKingdomFoilId, cards.scryfallId, cards.tcgplayerProductId, cards.mtgArenaId, cards.colorIndicator, cards.originalReleaseDate, cards.scryfallIllustrationId, cards.keywords, cards.setCode, cards.faceConvertedManaCost, cards.text, sets.totalSetSize, sets.tcgplayerGroupId, sets.baseSetSize, sets.block, set_translations.translation, set_translations.language, set_translations.setCode, foreign_data.language, foreign_data.text, rulings.text | — | — | — | cards, sets, set_translations, foreign_data, rulings, legalities |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, sets, set_translations, foreign_data, rulings, legalities |

### `bird-mini-dev-mysql-480`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | cards, set_translations, foreign_data, sets, rulings, legalities | cards, set_translations, foreign_data, sets, rulings, legalities | cards.cardKingdomId, cards.scryfallId, cards.cardKingdomFoilId, cards.mtgArenaId, cards.scryfallIllustrationId, cards.colorIndicator, cards.tcgplayerProductId, cards.scryfallOracleId, cards.originalReleaseDate, cards.flavorName, cards.keywords, cards.text, cards.flavorText, set_translations.translation, set_translations.language, foreign_data.language, foreign_data.text, foreign_data.flavorText, rulings.text | cards.cardKingdomId, cards.scryfallId, cards.cardKingdomFoilId, cards.mtgArenaId, cards.scryfallIllustrationId, cards.colorIndicator, cards.tcgplayerProductId, cards.scryfallOracleId, cards.originalReleaseDate, cards.flavorName, cards.keywords, cards.text, cards.flavorText, set_translations.translation, set_translations.language, foreign_data.language, foreign_data.text, foreign_data.flavorText, rulings.text | — | — | — | cards, set_translations, foreign_data, sets, rulings, legalities |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | cards, set_translations, foreign_data, sets, rulings, legalities |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | frpm, satscores, schools | frpm, satscores, schools | satscores.AvgScrMath, satscores.AvgScrRead, satscores.AvgScrWrite, schools.Virtual, schools.NCESDist, schools.NCESSchool, schools.School | satscores.AvgScrMath, satscores.AvgScrRead, satscores.AvgScrWrite, schools.Virtual, schools.NCESDist, schools.NCESSchool, schools.School | — | — | — | frpm, satscores, schools |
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
| 5 | `schema_retrieval` | — | initial_schema | — | — | users, posts, comments, posthistory, tags, badges | users, posts, comments, posthistory, tags, badges | users.Reputation, users.DownVotes, users.DisplayName, users.ProfileImageUrl, posts.OwnerDisplayName, posts.CommentCount, posts.LastEditorDisplayName, posts.FavoriteCount, posts.CommunityOwnedDate, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, comments.UserDisplayName, comments.Score, posthistory.UserDisplayName | users.Reputation, users.DownVotes, users.DisplayName, users.ProfileImageUrl, posts.OwnerDisplayName, posts.CommentCount, posts.LastEditorDisplayName, posts.FavoriteCount, posts.CommunityOwnedDate, posts.OwnerUserId, posts.AcceptedAnswerId, posts.Score, comments.UserDisplayName, comments.Score, posthistory.UserDisplayName | — | — | — | users, posts, comments, posthistory, tags, badges |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | users, posts, comments, posthistory, tags, badges |

### `bird-mini-dev-mysql-571`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | votes, users, posts, comments, posthistory, tags | votes, users, posts, comments, posthistory, tags | votes.VoteTypeId, votes.UserId, votes.PostId, users.DownVotes, users.UpVotes, users.AccountId, posts.OwnerUserId, posts.LastEditorUserId, posts.CommentCount, posts.FavoriteCount, comments.UserId, comments.PostId, posthistory.UserId, posthistory.PostId, tags.WikiPostId, tags.Count | votes.VoteTypeId, votes.UserId, votes.PostId, users.DownVotes, users.UpVotes, users.AccountId, posts.OwnerUserId, posts.LastEditorUserId, posts.CommentCount, posts.FavoriteCount, comments.UserId, comments.PostId, posthistory.UserId, posthistory.PostId, tags.WikiPostId, tags.Count | — | — | — | votes, users, posts, comments, posthistory, tags |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | votes, users, posts, comments, posthistory, tags |

### `bird-mini-dev-mysql-584`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | posts, posthistory, tags, comments, postlinks, users | posts, posthistory, tags, comments, postlinks, users | posts.LastEditorUserId, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.Body, posts.LastEditDate, posts.AcceptedAnswerId, posts.Title, posthistory.Comment, posthistory.RevisionGUID, posthistory.PostId, posthistory.Text, tags.WikiPostId, tags.ExcerptPostId, comments.PostId, comments.Text, postlinks.RelatedPostId, users.AboutMe | posts.LastEditorUserId, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.Body, posts.LastEditDate, posts.AcceptedAnswerId, posts.Title, posthistory.Comment, posthistory.RevisionGUID, posthistory.PostId, posthistory.Text, tags.WikiPostId, tags.ExcerptPostId, comments.PostId, comments.Text, postlinks.RelatedPostId, users.AboutMe | — | — | — | posts, posthistory, tags, comments, postlinks, users |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | posts, posthistory, tags, comments, postlinks, users |

### `bird-mini-dev-mysql-665`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | tags, posts, postlinks, posthistory, comments, votes | tags, posts, postlinks, posthistory, comments, votes | tags.WikiPostId, posts.AcceptedAnswerId, posts.AnswerCount, posts.CommentCount, posts.PostTypeId, posts.CommunityOwnedDate, posts.FavoriteCount, postlinks.RelatedPostId, postlinks.LinkTypeId, postlinks.PostId, posthistory.PostHistoryTypeId, posthistory.PostId, comments.PostId, votes.PostId | tags.WikiPostId, posts.AcceptedAnswerId, posts.AnswerCount, posts.CommentCount, posts.PostTypeId, posts.CommunityOwnedDate, posts.FavoriteCount, postlinks.RelatedPostId, postlinks.LinkTypeId, postlinks.PostId, posthistory.PostHistoryTypeId, posthistory.PostId, comments.PostId, votes.PostId | — | — | — | tags, posts, postlinks, posthistory, comments, votes |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | tags, posts, postlinks, posthistory, comments, votes |

### `bird-mini-dev-mysql-672`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | posts, comments, users, posthistory, votes, tags | posts, comments, users, posthistory, votes, tags | posts.FavoriteCount, posts.OwnerUserId, posts.LastEditorUserId, posts.CommentCount, posts.ViewCount, posts.OwnerDisplayName, comments.UserDisplayName, comments.UserId, comments.PostId, users.UpVotes, users.Location, users.DownVotes, users.ProfileImageUrl, users.WebsiteUrl, posthistory.UserDisplayName, posthistory.UserId, posthistory.PostId, votes.UserId, votes.PostId, tags.WikiPostId | posts.FavoriteCount, posts.OwnerUserId, posts.LastEditorUserId, posts.CommentCount, posts.ViewCount, posts.OwnerDisplayName, comments.UserDisplayName, comments.UserId, comments.PostId, users.UpVotes, users.Location, users.DownVotes, users.ProfileImageUrl, users.WebsiteUrl, posthistory.UserDisplayName, posthistory.UserId, posthistory.PostId, votes.UserId, votes.PostId, tags.WikiPostId | — | — | — | posts, comments, users, posthistory, votes, tags |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | posts, comments, users, posthistory, votes, tags |

### `bird-mini-dev-mysql-685`

- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; source=initial_schema, fallback
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：failed，尝试次数：2，失败码：model_timeout
- 诊断探针可用（不执行/不作为最终 SQL）：通过

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | posts, comments, posthistory, users, tags, votes | posts, comments, posthistory, users, tags, votes | posts.ViewCount, posts.LastEditorUserId, posts.Title, posts.AcceptedAnswerId, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.OwnerDisplayName, posts.FavoriteCount, posts.LastEditDate, posts.Tags, posts.AnswerCount, comments.UserDisplayName, comments.PostId, comments.Text, posthistory.UserDisplayName, posthistory.PostHistoryTypeId, posthistory.Text, users.UpVotes, users.DisplayName, users.DownVotes, users.ProfileImageUrl, users.LastAccessDate, users.Views, tags.WikiPostId, tags.ExcerptPostId | posts.ViewCount, posts.LastEditorUserId, posts.Title, posts.AcceptedAnswerId, posts.LastEditorDisplayName, posts.CommentCount, posts.OwnerUserId, posts.OwnerDisplayName, posts.FavoriteCount, posts.LastEditDate, posts.Tags, posts.AnswerCount, comments.UserDisplayName, comments.PostId, comments.Text, posthistory.UserDisplayName, posthistory.PostHistoryTypeId, posthistory.Text, users.UpVotes, users.DisplayName, users.DownVotes, users.ProfileImageUrl, users.LastAccessDate, users.Views, tags.WikiPostId, tags.ExcerptPostId | — | — | — | posts, comments, posthistory, users, tags, votes |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero, superpower, hero_power, hero_attribute, attribute, gender | superhero.superhero_name, superhero.full_name, superhero.hair_colour_id, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, hero_attribute.attribute_id, attribute.attribute_name | superhero.superhero_name, superhero.full_name, superhero.hair_colour_id, superpower.power_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, hero_attribute.attribute_id, attribute.attribute_name | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | superhero, superpower, hero_power, hero_attribute, attribute, gender |

### `bird-mini-dev-mysql-733`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, hero_power, hero_attribute, superpower, publisher, colour | superhero, hero_power, hero_attribute, superpower, publisher, colour | superhero.eye_colour_id, superhero.publisher_id, superhero.superhero_name, superhero.hair_colour_id, superhero.skin_colour_id, superhero.alignment_id, superhero.gender_id, superhero.height_cm, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, superpower.power_name, publisher.publisher_name, colour.colour | superhero.eye_colour_id, superhero.publisher_id, superhero.superhero_name, superhero.hair_colour_id, superhero.skin_colour_id, superhero.alignment_id, superhero.gender_id, superhero.height_cm, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, superpower.power_name, publisher.publisher_name, colour.colour | — | — | — | superhero, hero_power, hero_attribute, superpower, publisher, colour |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | superhero, hero_power, hero_attribute, superpower, publisher, colour |

### `bird-mini-dev-mysql-769`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, hero_power, hero_attribute, superpower, attribute, publisher | superhero, hero_power, hero_attribute, superpower, attribute, publisher | superhero.superhero_name, superhero.publisher_id, superhero.full_name, hero_power.hero_id, hero_power.power_id, hero_attribute.attribute_value, hero_attribute.hero_id, hero_attribute.attribute_id, superpower.power_name, attribute.attribute_name, publisher.publisher_name | superhero.superhero_name, superhero.publisher_id, superhero.full_name, hero_power.hero_id, hero_power.power_id, hero_attribute.attribute_value, hero_attribute.hero_id, hero_attribute.attribute_id, superpower.power_name, attribute.attribute_name, publisher.publisher_name | — | — | — | superhero, hero_power, hero_attribute, superpower, attribute, publisher |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | superhero, hero_power, hero_attribute, superpower, attribute, publisher |

### `bird-mini-dev-mysql-798`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | superhero, hero_power, hero_attribute, publisher, superpower, alignment | superhero, hero_power, hero_attribute, publisher, superpower, alignment | superhero.superhero_name, superhero.publisher_id, superhero.hair_colour_id, superhero.full_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, publisher.publisher_name, superpower.power_name | superhero.superhero_name, superhero.publisher_id, superhero.hair_colour_id, superhero.full_name, hero_power.hero_id, hero_power.power_id, hero_attribute.hero_id, publisher.publisher_name, superpower.power_name | — | — | — | superhero, hero_power, hero_attribute, publisher, superpower, alignment |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | superhero, hero_power, hero_attribute, publisher, superpower, alignment |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, results, laptimes, drivers, constructorstandings, qualifying | driverstandings, results, laptimes, drivers, constructorstandings, qualifying | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.raceId, results.fastestLapTime, results.driverId, results.laps, results.fastestLap, results.time, results.number, laptimes.raceId, laptimes.driverId, laptimes.time, drivers.driverRef, drivers.driverId, drivers.number, constructorstandings.raceId, qualifying.qualifyId, qualifying.driverId, qualifying.raceId, qualifying.number | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.raceId, results.fastestLapTime, results.driverId, results.laps, results.fastestLap, results.time, results.number, laptimes.raceId, laptimes.driverId, laptimes.time, drivers.driverRef, drivers.driverId, drivers.number, constructorstandings.raceId, qualifying.qualifyId, qualifying.driverId, qualifying.raceId, qualifying.number | — | — | — | driverstandings, results, laptimes, drivers, constructorstandings, qualifying |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, results, laptimes, drivers, constructorstandings, qualifying |

### `bird-mini-dev-mysql-857`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, constructorstandings, circuits, races, results, laptimes | driverstandings, constructorstandings, circuits, races, results, laptimes | driverstandings.raceId, driverstandings.position, constructorstandings.raceId, constructorstandings.position, circuits.circuitRef, circuits.lat, circuits.circuitId, circuits.lng, circuits.location, races.circuitId, results.raceId, results.positionText, results.laps, results.position, laptimes.raceId, laptimes.position | driverstandings.raceId, driverstandings.position, constructorstandings.raceId, constructorstandings.position, circuits.circuitRef, circuits.lat, circuits.circuitId, circuits.lng, circuits.location, races.circuitId, results.raceId, results.positionText, results.laps, results.position, laptimes.raceId, laptimes.position | — | — | — | driverstandings, constructorstandings, circuits, races, results, laptimes |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, constructorstandings, circuits, races, results, laptimes |

### `bird-mini-dev-mysql-872`

- Pipeline outcome：通过（已生成 SQL）
- Trace diagnosis：no trace diagnosis; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, results, laptimes, constructorstandings, qualifying, drivers | driverstandings, results, laptimes, constructorstandings, qualifying, drivers | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.raceId, results.driverId, results.fastestLapTime, results.fastestLapSpeed, results.fastestLap, results.time, results.number, laptimes.driverId, laptimes.raceId, laptimes.time, laptimes.lap, constructorstandings.raceId, qualifying.q3, qualifying.driverId, qualifying.raceId, qualifying.q2, qualifying.q1, qualifying.number, drivers.driverId, drivers.code, drivers.number | driverstandings.driverId, driverstandings.raceId, driverstandings.driverStandingsId, results.raceId, results.driverId, results.fastestLapTime, results.fastestLapSpeed, results.fastestLap, results.time, results.number, laptimes.driverId, laptimes.raceId, laptimes.time, laptimes.lap, constructorstandings.raceId, qualifying.q3, qualifying.driverId, qualifying.raceId, qualifying.q2, qualifying.q1, qualifying.number, drivers.driverId, drivers.code, drivers.number | — | — | — | driverstandings, results, laptimes, constructorstandings, qualifying, drivers |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, results, laptimes, constructorstandings, qualifying, drivers |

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
| 5 | `schema_retrieval` | — | initial_schema | — | — | account, order, loan, card, trans, client | account, order, loan, card, trans, client | account.district_id, account.account_id, account.date, order.account_id, order.bank_to, order.account_to, loan.account_id, loan.date, card.card_id, card.issued, card.disp_id, trans.account_id, trans.trans_id, trans.date, trans.account, client.district_id, client.client_id | account.district_id, account.account_id, account.date, order.account_id, order.bank_to, order.account_to, loan.account_id, loan.date, card.card_id, card.issued, card.disp_id, trans.account_id, trans.trans_id, trans.date, trans.account, client.district_id, client.client_id | — | — | — | account, order, loan, card, trans, client |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | account, client, trans, district, order, card | district | account.district_id, client.district_id, district.district_id, order.bank_to, order.k_symbol, card.disp_id | account.district_id, client.district_id, district.district_id, order.bank_to, order.k_symbol, card.disp_id | district.district_id, district.A10, district.A11, district.A12, district.A13, district.A14, district.A15, district.A16, district.A2, district.A3, district.A4, district.A5, district.A6, district.A7, district.A8, district.A9 | — | loan, card, order | account, trans, client, district, order, card |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | account, trans, client, district, order, card |

### `bird-mini-dev-mysql-930`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- Analysis 不可转换原因：schema_gap
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, constructorstandings, results, laptimes, constructorresults, races | driverstandings, constructorstandings, results, laptimes, constructorresults, races | driverstandings.driverStandingsId, driverstandings.driverId, driverstandings.raceId, driverstandings.position, constructorstandings.raceId, constructorstandings.position, results.driverId, results.raceId, results.rank, results.position, laptimes.raceId, laptimes.driverId, laptimes.position, constructorresults.raceId, races.raceId | driverstandings.driverStandingsId, driverstandings.driverId, driverstandings.raceId, driverstandings.position, constructorstandings.raceId, constructorstandings.position, results.driverId, results.raceId, results.rank, results.position, laptimes.raceId, laptimes.driverId, laptimes.position, constructorresults.raceId, races.raceId | — | — | — | driverstandings, constructorstandings, results, laptimes, constructorresults, races |
| 6 | `schema_reexploration` | 1 | rewrite_retrieval | schema_gap | new_tables_and_columns | driverstandings, results, constructorstandings, laptimes, constructorresults, races, drivers | drivers | driverstandings.driverId, driverstandings.driverStandingsId, results.driverId, drivers.driverRef, drivers.forename, drivers.driverId, drivers.surname | driverstandings.driverId, driverstandings.driverStandingsId, results.driverId, drivers.driverRef, drivers.forename, drivers.driverId, drivers.surname | drivers.driverId, drivers.driverRef, drivers.forename, drivers.surname, drivers.url, drivers.code, drivers.dob, drivers.nationality, drivers.number | — | — | driverstandings, constructorstandings, results, laptimes, constructorresults, races, drivers |
| 7 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, constructorstandings, results, laptimes, constructorresults, races, drivers |

### `bird-mini-dev-mysql-988`

- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- Analysis 不可转换原因：—
- Analysis 合同纠正：失败
- Analysis 语义重判：失败
- Best-effort：—，尝试次数：0，失败码：—
- 诊断探针可用（不执行/不作为最终 SQL）：失败

| Trace | Stage | Round | Source | Reason | Progress | Returned tables | New tables | Matched columns | Protected columns | New columns | Dropped protected columns | Pruned tables | Final schema tables |
|---:|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| 5 | `schema_retrieval` | — | initial_schema | — | — | driverstandings, drivers, laptimes, results, pitstops, constructorstandings | driverstandings, drivers, laptimes, results, pitstops, constructorstandings | driverstandings.driverId, driverstandings.driverStandingsId, drivers.driverId, drivers.nationality, laptimes.driverId, laptimes.time, results.driverId, results.fastestLapTime, results.fastestLapSpeed, results.fastestLap, results.laps, results.time, pitstops.driverId, pitstops.duration, pitstops.time, pitstops.stop, constructorstandings.constructorStandingsId | driverstandings.driverId, driverstandings.driverStandingsId, drivers.driverId, drivers.nationality, laptimes.driverId, laptimes.time, results.driverId, results.fastestLapTime, results.fastestLapSpeed, results.fastestLap, results.laps, results.time, pitstops.driverId, pitstops.duration, pitstops.time, pitstops.stop, constructorstandings.constructorStandingsId | — | — | — | driverstandings, drivers, laptimes, results, pitstops, constructorstandings |
| 6 | `analysis` | — | — | — | — | — | — | — | — | — | — | — | driverstandings, drivers, laptimes, results, pitstops, constructorstandings |


## 失败详情

### `bird-mini-dev-mysql-1002`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- 问题：result_mismatch:column_mismatch
- Runner 耗时：127.43 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1","column_2"] | ["column_0","column_1","column_2","column_3"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CONCAT(d.forename, ' ', d.surname) AS full_name, d.nationality, r.name AS race_name FROM drivers d JOIN results res ON d.driverId = res.driverId JOIN races r ON res.raceId = r.raceId WHERE d.dob = (SELECT MAX(dob) FROM drivers) AND r.date = (SELECT MIN(r2.date) FROM results res2 JOIN races r2 ON res2.raceId = r2.raceId WHERE res2.driverId = d.driverId) LIMIT 1
````

Gold SQL：

````sql
SELECT `T1`.`forename`, `T1`.`surname`, `T1`.`nationality`, `T3`.`name` FROM `drivers` AS `T1` INNER JOIN `driverStandings` AS `T2` ON `T1`.`driverId` = `T2`.`driverId` INNER JOIN `races` AS `T3` ON `T2`.`raceId` = `T3`.`raceId` ORDER BY `T1`.`dob` DESC LIMIT 1
````

### `bird-mini-dev-mysql-1149`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：61.40 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT CAST(COUNT(CASE WHEN SEX = 'M' AND Admission = '+' THEN ID END) AS DOUBLE) / NULLIF(COUNT(CASE WHEN SEX = 'M' AND Admission = '-' THEN ID END), 0) AS percentage FROM patient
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- 问题：result_mismatch:row_mismatch
- Runner 耗时：108.15 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT 100.0 * (be.bal - bs.bal) / NULLIF(bs.bal, 0) AS increase_rate FROM (SELECT balance AS bal FROM trans WHERE account_id = (SELECT account_id FROM loan WHERE date = '1993-07-05' ORDER BY loan_id LIMIT 1) AND date = '1993-03-22' ORDER BY trans_id DESC LIMIT 1) bs, (SELECT balance AS bal FROM trans WHERE account_id = (SELECT account_id FROM loan WHERE date = '1993-07-05' ORDER BY loan_id LIMIT 1) AND date = '1998-12-27' ORDER BY trans_id DESC LIMIT 1) be;
````

Gold SQL：

````sql
SELECT
  CAST((
    SUM(CASE WHEN `T3`.`date` = '1998-12-27' THEN `T3`.`balance` ELSE 0 END) - SUM(CASE WHEN `T3`.`date` = '1993-03-22' THEN `T3`.`balance` ELSE 0 END)
  ) AS DOUBLE) * 100 / SUM(CASE WHEN `T3`.`date` = '1993-03-22' THEN `T3`.`balance` ELSE 0 END)
FROM `loan` AS `T1`
INNER JOIN `account` AS `T2`
  ON `T1`.`account_id` = `T2`.`account_id`
INNER JOIN `trans` AS `T3`
  ON `T3`.`account_id` = `T2`.`account_id`
WHERE
  `T1`.`date` = '1993-07-05'
````

### `bird-mini-dev-mysql-1189`

- 难度：hard
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：84.20 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT ID) FROM examination WHERE Thrombosis = 2 AND `ANA Pattern` = 'S' AND `aCL IgM` > (SELECT (AVG(`aCL IgM`) + AVG(`aCL IgM`)) * 0.2 FROM examination)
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：88.78 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1","column_2"] | ["column_0","column_1","column_2"] |
| 行数 | 73 | 73 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DISTINCT p.ID, p.Diagnosis, (YEAR(CURRENT_TIMESTAMP) - YEAR(p.Birthday)) AS age FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE l.RBC < 3.5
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：55.79 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 5 | 76 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT DISTINCT p.ID FROM laboratory l JOIN patient p ON l.ID = p.ID WHERE YEAR(l.Date) = 1984 AND (YEAR(CURDATE()) - YEAR(p.Birthday)) < 50 AND l.PLT BETWEEN 100 AND 400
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：71.02 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT 100.0 * CAST(SUM(CASE WHEN has_abn = 1 AND SEX = 'F' THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(SUM(CASE WHEN has_abn = 1 THEN 1 ELSE 0 END), 0) AS percentage FROM (SELECT p.ID, p.SEX, MAX(CASE WHEN l.PT >= 14 THEN 1 ELSE 0 END) AS has_abn FROM patient AS p JOIN laboratory AS l ON p.ID = l.ID WHERE (YEAR(CURRENT_TIMESTAMP()) - YEAR(p.Birthday)) > 55 GROUP BY p.ID, p.SEX) AS t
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：54.32 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(*) AS patient_count FROM patient p WHERE p.Description IS NULL AND EXISTS (SELECT 1 FROM laboratory l WHERE l.ID = p.ID AND l.CRP = '+')
````

Gold SQL：

````sql
SELECT COUNT(T1.ID) FROM Patient AS T1 INNER JOIN Laboratory AS T2 ON T1.ID = T2.ID WHERE (T2.CRP = '+' ) AND T1.Description IS NULL;
````

### `bird-mini-dev-mysql-1265`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：41.62 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT p.ID) FROM patient p JOIN laboratory l ON p.ID = l.ID WHERE p.Admission = '+' AND l.RNP IN ('-', '+-')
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
- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; reason=no_schema_progress, neighbor_no_schema_progress; source=initial_schema, rewrite_retrieval, neighbor, fallback
- 问题：missing_final_sql, unexpected_followup
- Runner 耗时：63.65 秒

### `bird-mini-dev-mysql-1505`

- 难度：easy
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：74.59 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT c.CustomerID) FROM customers c JOIN yearmonth y ON c.CustomerID = y.CustomerID WHERE c.Currency = 'EUR' AND y.Consumption > 1000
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：55.98 秒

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

### `bird-mini-dev-mysql-402`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：114.39 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0","column_1"] | ["column_0"] |
| 行数 | 104 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT id, 100.0 * (SELECT COUNT(*) FROM cards WHERE isStorySpotlight = 1 AND isTextless = 0) / NULLIF((SELECT COUNT(*) FROM cards), 0) AS percentage FROM cards WHERE isStorySpotlight = 1 AND isTextless = 0 ORDER BY id
````

Gold SQL：

````sql
SELECT
  CAST(SUM(CASE WHEN `isTextless` = 0  AND `isStorySpotlight` = 1 THEN 1 ELSE 0 END) AS DOUBLE) * 100 / COUNT(`id`)
FROM `cards`
````

### `bird-mini-dev-mysql-480`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：51.86 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 0 | 2 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT flavorText FROM foreign_data WHERE language = 'Italian' AND name = 'Ancestor''s Chosen' LIMIT 1
````

Gold SQL：

````sql
SELECT
  `T2`.`flavorText`
FROM `cards` AS `T1`
INNER JOIN `foreign_data` AS `T2`
  ON `T2`.`uuid` = `T1`.`uuid`
WHERE
  `T1`.`name` = 'Ancestor''s Chosen' AND `T2`.`language` = 'Italian'
````

### `bird-mini-dev-mysql-584`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：90.38 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 14249 | 8 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT c.Text FROM comments c WHERE c.UserId IN (SELECT DISTINCT ph.UserId FROM posthistory ph JOIN posts p ON ph.PostId = p.Id WHERE p.Title = 'Why square the difference instead of taking the absolute value in standard deviation?' AND ph.UserId IS NOT NULL);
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

### `bird-mini-dev-mysql-672`

- 难度：medium
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:row_mismatch
- Runner 耗时：57.41 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 1 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT COUNT(DISTINCT u.Id) FROM users u JOIN posts p ON u.Id = p.OwnerUserId WHERE u.Location = 'United Kingdom' AND p.FavoriteCount >= 4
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
- Pipeline outcome：失败（未生成 SQL）
- Trace diagnosis：analysis or structured-output failure; source=initial_schema, fallback
- 问题：missing_final_sql, pipeline_error
- Runner 耗时：170.27 秒
- 安全错误诊断：

  | error_code | initial_error_code | healer_error_code | execution_error_code | cause_type | provider_code | HTTP | retryable | attempts | reason_detail |
  |---|---|---|---|---|---|---:|---|---:|---|
  | analysis_failed | — | — | — | ModelTimeoutError | model_timeout | — | 是 | — | — |

### `bird-mini-dev-mysql-930`

- 难度：easy
- 状态：failed
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema, rewrite_retrieval
- 问题：result_mismatch:row_count_mismatch
- Runner 耗时：89.03 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0"] |
| 行数 | 1 | 37 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT r.name FROM results res JOIN drivers d ON res.driverId = d.driverId JOIN races r ON res.raceId = r.raceId WHERE d.forename = 'Lewis' AND d.surname = 'Hamilton' ORDER BY res.rank ASC LIMIT 1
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
- Pipeline outcome：失败（已生成 SQL）
- Trace diagnosis：semantic mismatch; source=initial_schema
- 问题：result_mismatch:column_mismatch
- Runner 耗时：81.92 秒

| 结果 | Agent | Gold |
|---|---|---|
| 列 | ["column_0"] | ["column_0","column_1"] |
| 行数 | 3 | 3 |
| 执行错误 | — | — |

Agent SQL：

````sql
SELECT d.driverId FROM drivers d JOIN pitstops p ON d.driverId = p.driverId WHERE d.nationality = 'German' AND YEAR(d.dob) BETWEEN 1980 AND 1985 GROUP BY d.driverId ORDER BY AVG(CAST(p.duration AS DECIMAL(10,3))) ASC LIMIT 3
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
