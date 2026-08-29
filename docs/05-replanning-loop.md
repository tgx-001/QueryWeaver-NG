# 05 Text2SQL 编排与动态重规划

> 相关代码：api/core/text2sql.py、api/core/pipeline.py、api/graph.py。

## 1. 入口与输出

> 📎 相关代码：`api/core/text2sql.py:71-89`、`api/core/text2sql.py:154-168`、`api/core/text2sql.py:256-783`、`api/core/text2sql.py:784-925`。

run_query 和 run_confirmed 是异步生成器。它们产生普通事件字典，最后产生内部的 _Final(QueryResult) 哨兵。HTTP 路由会将普通事件编码为 JSON 并附加固定分隔符；_Final 不直接发送，而用于用量统计、成功历史和 CSV 落盘。

ChatRequest 的主要字段为 chat、可选 result、instructions、custom_api_key、custom_model、use_user_rules、use_memory。聊天历史最多保留 Config.SHORT_MEMORY_LENGTH，当前为 5 条问题；只有当问题历史被截断时，配套结果历史才会同时截断为最多 4 条。

## 2. run_query 当前顺序

> 📎 相关代码：`api/core/text2sql.py:256-783`、`api/core/pipeline.py:99-137`。

1. 解析私有或演示 graph_id，校验对话和可选自定义模型。
2. 读取 Database.description、Database.url，并按 use_user_rules 读取 user_rules。
3. 发送 Step 1 和 Step 1a，确定源数据库类型和加载器。
4. 先执行 RelevancyAgent；单次请求由 RELEVANCY_TIMEOUT_SECONDS 限制，瞬态错误或格式错误按 1、2、4 秒退避重试，成功时发送 Step 1b。
5. 相关性通过后，并发执行 schema find 和可选的指标 find_metrics，完成后发送 Step 1c。
6. 若 use_memory 为真，初始化 MemoryTool 并读取记忆；失败或超时只禁用本次记忆，随后发送 Step 1d。
7. AnalysisAgent 使用 schema、数据库描述、用户规则、请求 instructions、指标上下文和可选记忆生成分析与 SQL。
8. 若缺少 schema 元素，进入有界重探索循环。
9. 对最终 SQL 发送一次 sql_query 事件，随后进行安全检查、执行、修复、刷新和结果表达。

## 3. 相关性守门

> 📎 相关代码：`api/agents/relevancy_agent.py:81-115`、`api/core/text2sql.py:313-368`、`api/agents/utils.py:36-49`。

RelevancyAgent 是生成模型调用。一次初始调用加最多三次重试共享同一个预算，退避间隔固定为 1、2、4 秒。超时、限流、连接失败和可重试服务错误参与重试；鉴权失败和额度耗尽不会做无效重试。

模型请求或 JSON/Pydantic 格式校验失败时都会进入这一预算。格式错误后，Agent 把安全的纠错要求作为新消息回传模型，要求只返回完整 JSON。全部尝试仍失败时，Relevancy 按 `On-topic` fail-open，发送“继续 SQL analysis”的 Step 1b，由更强的 Analysis、Governance 和执行边界继续判断；模型明确且可解析地返回 Off-topic/Inappropriate 时仍发送 followup_questions。

Legacy 和 Pipeline V2 的外层等待预算会自动覆盖完整重试周期，避免在第二次请求途中被原阶段超时提前取消。

为避免同一兼容端点的生成请求相互排队，schema 描述改写直到相关性通过后才启动。对于模型原始 ID 以 qwen3 开头的端点，可按配置向相关性请求附加 enable_thinking=false。

## 4. 重探索循环

> 📎 相关代码：`api/core/text2sql.py:460-521`、`api/graph.py:392-422`、`api/graph.py:277-340`。

只有 AnalysisAgent 同时满足以下条件时才补查：

- is_sql_translatable 为 false；
- table_descriptions 或 column_descriptions 有非空通用描述；
- 还未达到 SCHEMA_REEXPLORATION_ROUNDS，默认 3。

每轮步骤：

1. normalize_descriptions 清除空值、按逗号或换行拆分、跨轮去重，并且每类最多保留 5 条；
2. 走 find 的路径 B，直接 embedding 后检索；
3. 合并新表，发送 schema_reexploration 事件；
4. 若没有新增表则停止；否则记录轮次、应用 schema 预算；
5. 把失败分析的紧凑摘要写入同一个 AnalysisAgent 的消息历史，再重新分析。

循环结束于成功生成 SQL、没有描述、没有新表、检索异常或达到上限。当前事件文本仍使用 Step 1b: Re-exploring schema，即使初始相关性步骤也使用 Step 1b；客户端应以 type 和字段识别事件，而不是仅解析文本。

## 5. SQL 安全、执行与修复

> 📎 相关代码：`api/core/pipeline.py:315-354`、`api/core/pipeline.py:355-369`、`api/core/pipeline.py:370-385`、`api/core/pipeline.py:386-428`、`api/agents/healer_agent.py:17-296`、`api/core/text2sql.py:566-711`。

生成 SQL 会针对已加载表名自动补充必要的引用符。detect_destructive_operation 将非只读 AST 根、可执行注释、未知或无法解析 SQL 视为需要确认：

- 演示图上的破坏性操作直接拒绝；
- 私有图上先发送 destructive_confirmation，再由 /confirm 执行；
- 已确认路径不执行自动 SQL 修复。

普通 SQL 使用 loader_class.execute_sql_query 在线程中运行，并由 QUERY_TIMEOUT_SECONDS 限制等待时间。首次执行失败后，HealerAgent 最多尝试三次；每次修复后的执行仍在线程中运行，且若修复 SQL 成为破坏性操作则被拒绝。

对于 DDL 或其他加载器标记的 schema 修改操作，执行成功后发送 schema_refresh 和 refresh_status 相关事件，并进行 schema 刷新。刷新失败不会回滚已经在源数据库执行成功的 DDL。

## 6. 结果与副作用

> 📎 相关代码：`api/core/text2sql.py:212-255`、`api/core/result_models.py:66-161`、`api/core/pipeline.py:493-555`、`api/history/service.py:57-104`、`api/routes/graphs.py:38-73`。

成功执行可产生：

- query_result，包含最多 QUERY_MAX_ROWS 行；
- result_truncated，若数据库实际结果超过行数上限；
- healing_success 或 healing_failed；
- Step 3，或者 DDL 后的 Step 4；
- ai_response。

最终 QueryResult 包含 SQL、行结果、自然语言响应、confidence、执行耗时、is_valid、is_destructive、requires_confirmation、重探索轮次和补充表、截断状态，以及 missing_information、ambiguities、explanation 和 error_message。

如果 MemoryTool 对本次可用，成功或失败执行后的查询记忆、对话记忆和清理均以后台任务方式调度，不阻塞最终响应。HTTP 路由仅当最终结果有效、无错误、带 SQL 且不等待确认时写入查询历史和 CSV。
