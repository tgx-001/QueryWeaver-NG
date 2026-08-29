# 02 存储层设计：Neo4j 与 Chroma

> 相关代码：api/storage、api/extensions.py、api/core/db_resolver.py、api/history、api/metrics。

## 1. 当前选择

> 📎 相关代码：`api/storage/stores.py:21-30`、`api/storage/neo4j_store.py:18-128`、`api/storage/chroma_store.py:23-164`。

项目将关系与属性存于 Neo4j，将相似度检索索引存于 Chroma。应用层先从 Chroma 得到候选表、列或指标，再回 Neo4j 获取完整结构并做图扩展。Graphiti 的长期记忆也使用 Neo4j，但由 Graphiti 自己管理节点和关系。

这种拆分的直接优势是：schema 向量索引可以独立调整、重建或替换，而不改变 Cypher 图模型；Chroma 的向量查询与 Neo4j 的关系遍历各自采用合适的接口。代价是没有跨库事务，写入与清理必须按生命周期规约进行。

把 embedding 作为 Neo4j 节点属性并在一个图数据库中完成向量检索也是可行方案，但不是当前实现。若改用该方案，需要重写 Chroma 适配器、schema/指标/记忆检索、启动初始化和所有相关测试；不能仅靠配置切换。

## 2. Neo4j 数据模型

> 📎 相关代码：`api/storage/neo4j_store.py:18-128`、`api/storage/storage_sync.py:126-202`。

### 2.1 Schema 图

> 📎 相关代码：`api/storage/neo4j_store.py:55-83`、`api/storage/storage_sync.py:126-202`。

| 标签 | 关键属性 | 用途 |
|---|---|---|
| Database | graph_id、name、description、url、user_rules | 一个已加载的数据源 |
| Table | graph_id、name、description、foreign_keys | 表及其语义描述 |
| Column | graph_id、table_name、name、type、nullable、key_type、description | 列及其描述、样例值后缀 |

关系如下：

- Column - BELONGS_TO - Table；
- Column - REFERENCES - Column，属性包含 rel_name 和 note。

启动时创建 Database.graph_id、Table(graph_id,name) 和 Column(graph_id,table_name,name) 的唯一约束。Neo4j Community 版只使用一个物理数据库；graph_id 是逻辑隔离边界，不是 Neo4j 的独立数据库。

### 2.2 指标、历史与记忆

> 📎 相关代码：`api/metrics/store.py:70-153`、`api/storage/neo4j_store.py:95-113`、`api/history/service.py:57-104`。

| 数据 | Neo4j 形态 |
|---|---|
| 已发布指标 | Metric、MetricCaliber，及可解析字段的 USES 关系 |
| 指标导入审核 | MetricImport，草稿与已发布状态均保留 |
| 成功查询历史 | QueryHistory，含 user_id、graph_id、问题、SQL、响应、预览和 CSV 相对路径 |
| Graphiti 记忆 | Graphiti 创建的节点和关系，以 hashed group_id 限定用户与数据库作用域 |

删除完整数据库时，delete_graph 会删除 schema、Metric、MetricCaliber、MetricImport，以及传入的 Graphiti group_id 对应节点。当前 Text2SQL 删除入口不会删除 QueryHistory 节点或 CSV 文件；它们会作为已删除数据库的历史记录保留。

### 2.3 源数据库连接串

> 📎 相关代码：`api/storage/storage_sync.py:126-202`、`api/core/pipeline.py:138-180`。

Database.url 当前保存在 Neo4j，用于后续 SQL 执行与 schema 刷新，可能包含源库用户名和密码。API 响应不会返回该字段，但部署者仍须将 Neo4j 视为敏感数据存储：限制访问、加密备份、定期轮换源库凭据，并使用权限受限的源库账号。

## 3. Chroma 集合

> 📎 相关代码：`api/storage/chroma_store.py:23-164`、`api/app_factory.py:110-125`。

应用启动会创建四个固定集合，使用 L2 距离且 embedding 一律由项目的模型适配器显式生成：

| 集合 | 内容 | 主要 metadata 过滤 |
|---|---|---|
| qw_schema_tables | 表描述 | graph_id、name |
| qw_schema_columns | 列描述 | graph_id、table_name、name |
| qw_query_memories | 用户问题及其 SQL 成败信息 | graph_id、user_id |
| qw_metrics | 指标名称、别名、说明与口径摘要 | graph_id、metric_name |

表和列使用确定性标识并通过 upsert 覆盖同一 schema 实体。查询记忆也用内容派生的稳定标识，重复问题和 SQL 会刷新同一条向量记录。指标向量的标识由 graph_id 与指标名的哈希组成。

Chroma 没有异步客户端，ChromaStore 的 get、query、upsert、delete、get_or_create_collection 等调用均在线程中运行。

## 4. Schema 写入与刷新

> 📎 相关代码：`api/storage/storage_sync.py:203-321`、`api/core/text2sql.py:941-1013`。

### 4.1 初次加载

> 📎 相关代码：`api/storage/storage_sync.py:203-241`、`api/storage/storage_sync.py:279-294`、`api/core/schema_loader.py:100-146`。

write_schema 的顺序为：

1. prepare_schema 生成表描述、数据库描述和表/列 embedding；
2. 提交 Neo4j 的 Database、Table、Column 与关系；
3. upsert 两个 schema Chroma 集合。

如果表描述或 embedding 失败，prepare 阶段会尽可能采用降级描述或跳过失败 embedding；不会因为 Chroma 缺失而阻止 Neo4j 成为结构权威。

### 4.2 刷新

> 📎 相关代码：`api/storage/storage_sync.py:295-314`、`api/core/text2sql.py:941-969`。

refresh_schema 先完成 prepare，旧快照仍可用。只有准备完成后，才删除该 graph_id 的 Database/Table/Column 与两个 schema 向量集合，再提交新快照。这样连接、元数据读取或模型准备失败时不会先破坏旧 schema。

该操作不删除业务指标或查询历史，也不会重新解析指标公式。因此 schema 变更后，已发布指标的 USES 关系可能需要管理员重新审核或更新。

### 4.3 删除语义

> 📎 相关代码：`api/storage/storage_sync.py:315-321`、`api/core/text2sql.py:992-1013`、`api/storage/neo4j_store.py:84-113`。

| 操作 | 删除范围 |
|---|---|
| storage_sync.delete_schema | Database、Table、Column 和两个 schema 向量集合 |
| storage_sync.refresh_schema | 先准备，再替换上述 schema 快照 |
| text2sql.delete_database | schema、指标、指标向量、查询记忆和 Graphiti 记忆；当前不删除 QueryHistory 或 CSV |

每个存储写入本身可重试，但 Neo4j 与 Chroma 之间没有原子事务。发生部分失败时，Neo4j 是 schema 权威；重新刷新 schema 可以重建向量索引。

## 5. 存储访问约定

> 📎 相关代码：`api/extensions.py:12-15`、`api/core/db_resolver.py:16-22`、`api/storage/stores.py:21-30`。

- 服务端通过 api.extensions.db 使用共享 Stores；SDK/测试可注入 Stores，由 api.core.db_resolver 解析。
- 所有 Neo4j 查询都应按 graph_id 限定；QueryHistory 还必须按 user_id 限定。
- Chroma 查询必须提供相应 metadata 过滤，查询记忆必须同时过滤 graph_id 和 user_id。
- 上层模块不应直接创建 Neo4j 或 Chroma 客户端，应通过 storage 适配器访问。
