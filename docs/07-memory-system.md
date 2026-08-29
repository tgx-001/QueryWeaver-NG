# 07 记忆系统

> 相关代码：api/memory、api/core/pipeline.py、api/core/text2sql.py。

## 1. 组成与启用条件

> 📎 相关代码：`api/memory/memory_tool.py:46-134`、`api/core/text2sql.py:59-65`、`api/memory/memory_tool.py:533-557`。

MemoryTool 将两类长期信息结合：

| 层 | 存储 | 内容 |
|---|---|---|
| 查询记忆 | Chroma 的 qw_query_memories | 相似问题、SQL、成功状态、错误和时间戳 |
| 对话知识 | Graphiti on Neo4j | 用户摘要、数据库实体、对话 episode 和可检索事实 |

每个 ChatRequest 默认 use_memory 为 true。MemoryTool 只有在 Graphiti 可导入、Neo4jDriver 可初始化、LLM_API_KEY 和 embedding 凭据均已配置时才启用。任一条件不满足时，工具返回 memory_enabled=false，Text2SQL 继续工作但不使用或写入记忆。

Graphiti 使用统一的 OpenAI-compatible LLM 配置、项目 embedding 适配器和无外部模型依赖的 Reciprocal Rank Fusion 重排器。LLM_SMALL_MODEL 可选；未设置时 Graphiti 使用 LLM_MODEL。

## 2. 隔离范围

> 📎 相关代码：`api/memory/scope.py:10-13`、`api/memory/scope.py:16-23`、`api/memory/memory_tool.py:71-119`。

每个用户与数据库组合拥有：

- Chroma 查询记忆 metadata 过滤：graph_id 和 user_id；
- Graphiti group_id：由 user_id 与 graph_id 的 SHA-256 派生，避免把原始标识放入 group id。

Graphiti 写入前会检查 add_episode 是否接受 group_id；不支持该参数的 Graphiti 版本会拒绝无作用域写入。创建时还确保当前作用域有用户 Entity、Database Entity 和 HAS_DATABASE 关系。

## 3. 读取

> 📎 相关代码：`api/memory/memory_tool.py:390-445`、`api/memory/memory_tool.py:306-334`、`api/memory/memory_tool.py:335-354`、`api/memory/memory_tool.py:355-389`。

初始化成功后，search_memories 并发读取：

1. 当前用户的 Graphiti 摘要；
2. 以当前数据库实体为中心的 Graphiti 事实；
3. Chroma 中相似的成功和失败查询。

任一子查询失败会单独降级为空。组合后的文本只作为 AnalysisAgent 的低优先级上下文。MemoryTool 的创建与读取由 MEMORY_SEARCH_TIMEOUT_SECONDS 限制；超时或异常时主链路继续，不等待记忆。

## 4. 写入和清理

> 📎 相关代码：`api/memory/memory_tool.py:135-168`、`api/memory/memory_tool.py:169-199`、`api/memory/memory_tool.py:200-243`、`api/memory/memory_tool.py:244-305`、`api/memory/memory_tool.py:446-497`、`api/core/pipeline.py:493-555`、`api/core/text2sql.py:256-783`。

在 SQL 执行完成后，如果本次 MemoryTool 可用，编排器以后台任务：

- 保存查询记忆；
- 用 LLM 总结对话，写入 Graphiti episode 并更新用户摘要；
- 调用 clean_memory。

相同 user_id、graph_id、问题和 SQL 的查询记忆使用稳定哈希 ID，会覆盖旧记录并刷新 timestamp。清理保留最新的最多 size 条记录，默认调用参数是 10000；若设置 MEMORY_TTL_SECONDS，也会删除过期 Chroma 条目。Graphiti 清理会保留用户和数据库的固定实体，并按创建时间删除超额节点。

MEMORY_CLEANUP_INTERVAL_SECONDS 当前仅被读取为配置值，应用中没有独立的周期调度器。实际清理是在带记忆的查询完成后触发；不要把该变量误解为已经生效的后台定时任务。

## 5. 删除数据库

> 📎 相关代码：`api/core/text2sql.py:992-1013`、`api/storage/neo4j_store.py:95-112`、`api/memory/scope.py:10-13`。

删除私有数据库时，Text2SQL 删除入口会：

- 向 Neo4j delete_graph 传入当前用户/数据库的 memory_group_id；
- 删除该用户和该图范围内的查询记忆向量。

这不会清理其他用户对同一数据库名称或其他数据库的记忆。演示图不可删除。

## 6. 运维注意

- Graphiti 与 graphiti-core 版本耦合，升级后应测试 Neo4jDriver 构造、add_episode 的 group_id 参数和搜索行为。
- 查询记忆、对话摘要和结果可能携带业务信息，应按源数据敏感级别配置访问控制、日志与保留期。
- MemoryTool 是可选增强，不是权限系统，也不应作为唯一的对话状态来源。
