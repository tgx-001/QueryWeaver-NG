# 04 混合检索层

> 相关代码：api/graph.py、api/core/text2sql.py、api/storage。

> 本文描述当前已实现行为。下一阶段“表/列向量融合重排 + Connector 拓扑预算 + Analysis 定向重检索 + 条件式 Neighbor fallback”的设计见 [25 Schema 检索融合重排与条件式 Neighbor 方案](25-schema-retrieval-fusion-and-fallback.md)。

## 1. 目标与输入输出

> 📎 相关代码：`api/graph.py:277-340`、`api/graph.py:29-50`。

find 负责根据当前问题返回可供 AnalysisAgent 使用的 schema 表集合。输出每项是四元素列表：

| 位置 | 内容 |
|---:|---|
| 0 | 表名 |
| 1 | 表描述 |
| 2 | 以 Foreign keys: 开头的外键 JSON 文本 |
| 3 | 列字典列表，包含 columnName、description、dataType、keyType、nullable |

它只检索已加载、且 metadata 或节点的 graph_id 与当前数据库匹配的数据。

## 2. 两条入口路径

> 📎 相关代码：`api/graph.py:277-340`、`api/graph.py:94-124`。

### 路径 A：初次检索

> 📎 相关代码：`api/graph.py:94-124`、`api/graph.py:277-340`。

初次查询不传 descriptions。find 调用内部的 LLM 描述改写器，将最新问题和之前的问题转换为表描述与列描述；该调用要求 Descriptions 结构化输出。改写失败、描述为空或改写后的向量召回为空时，find 会用原始当前问题再做一次 embedding 召回。

### 路径 B：重探索

> 📎 相关代码：`api/graph.py:277-340`、`api/core/text2sql.py:468-520`。

动态重规划将 AnalysisAgent 产生的 tables 和 columns 描述直接传给 find。此时完全跳过 LLM 描述改写，只做 embedding、向量召回和图扩展。因此每一轮补查不会额外消耗生成模型调用。

## 3. 三阶段检索

> 📎 相关代码：`api/graph.py:125-183`、`api/graph.py:184-276`、`api/graph.py:341-364`。

### 3.1 向量召回

> 📎 相关代码：`api/graph.py:125-183`。

项目对表描述和列描述调用 Config.EMBEDDING_MODEL.embed，然后：

- 在 qw_schema_tables 中按 graph_id 查询表描述；
- 在 qw_schema_columns 中按 graph_id 查询列描述，并把命中列映射到所属表。

每个描述使用 VECTOR_TOP_K，默认 3。表命中先入列表，再追加列命中的父表，并按首次出现去重。embedding 或单个 Chroma 查询失败时只记录警告，并把该部分结果降级为空。

### 3.2 图扩展

> 📎 相关代码：`api/graph.py:184-216`、`api/graph.py:217-238`、`api/graph.py:239-276`。

有命中表时，系统在 Neo4j 依次读取：

1. 命中表的一跳外键邻居；
2. 命中表两两之间、最多六跳的所有最短路径中的表，主键列会映射回父表；
3. 命中、连接表和邻居表的完整表/列详情。

结果优先级为：原始向量命中、连接表、邻居表。图扩展并不是一次 Cypher 往返；当前实现按上述职责分别查询。

### 3.3 合并与归一化

> 📎 相关代码：`api/graph.py:341-364`。

merge_table_results 保持已存在表的顺序，只为新表补齐外键文本前缀并复制列字典。它不会反复处理旧条目，以避免外键前缀被重复叠加。

## 4. Schema 预算

> 📎 相关代码：`api/graph.py:365-391`、`api/graph.py:392-422`。

apply_schema_budget 在重探索添加的新表描述后，按已编码的优先级截断到 MAX_SCHEMA_TABLES，默认 30。初始检索结果不会在第一次获取后立即裁剪；预算在每轮补查合并后生效。被本轮发现的表会带 newly discovered, round N 的描述标记。

## 5. 失败边界

> 📎 相关代码：`api/core/text2sql.py:390-393`、`api/core/text2sql.py:477-483`、`api/graph.py:125-183`、`api/graph.py:217-276`。

- 初次 find 在编排器中受 LLM_REQUEST_TIMEOUT_SECONDS 与 EMBEDDING_REQUEST_TIMEOUT_SECONDS 之和约束；
- 重探索中的 find 没有额外 wait_for 包装，异常会停止本轮重探索并转入后续追问逻辑；
- 改写召回为空时先用原始问题 embedding 重试；仍为空时，仅当表数不超过 `FULL_SCHEMA_FALLBACK_MAX_TABLES` 才加载完整 Schema；
- 大库或没有任何 Schema 节点时不加载全库，Pipeline V2 以 `schema_retrieval_empty` 结束，不会把空 Schema 交给 Analysis；
- 图扩展的邻居或最短路径查询失败会降级为空；完整表详情查询的未处理异常会由调用方处理。

检索结果是给模型的候选上下文，而不是查询权限边界。生成 SQL 前仍需依赖 AnalysisAgent 的 schema 约束和数据库权限。
