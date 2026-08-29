# 06 智能体与模型调用契约

> 相关代码：api/agents、api/agents/utils.py、api/model_errors.py。

## 1. 当前智能体

> 📎 相关代码：`api/agents/relevancy_agent.py:81-115`、`api/agents/analysis_agent.py:29-407`、`api/agents/follow_up_agent.py:31-79`、`api/agents/healer_agent.py:17-333`、`api/agents/response_formatter_agent.py:41-142`。

| 智能体 | 主方法 | 职责 |
|---|---|---|
| RelevancyAgent | get_answer | 判断问题是否可作为数据库读写请求处理 |
| AnalysisAgent | get_analysis | 使用候选 schema 生成 SQL 或说明为何不能生成 |
| FollowUpAgent | generate_follow_up_question | 在无法生成 SQL 时生成简短澄清问题 |
| HealerAgent | heal_and_execute | 在首次执行失败后生成修复 SQL 并重新执行 |
| ResponseFormatterAgent | format_response | 将执行结果表达为面向用户的自然语言答案 |

当前没有 TaxonomyAgent；不要在新代码或文档中引用该模块。

## 2. 统一模型调用

> 📎 相关代码：`api/agents/utils.py:51-146`、`api/model_errors.py:4-90`。

run_completion 使用 LiteLLM 的原生异步 acompletion，并统一传入：

- OpenAI-compatible 的模型标识、API Key 与 Base URL；
- LLM_REQUEST_TIMEOUT_SECONDS 作为底层和应用层超时；
- LiteLLM `max_retries=0`，避免 SDK 重试与应用重试叠加；
- 应用层执行一次初始调用和最多三次重试，按 1、2、4 秒指数退避；
- 自定义模型与自定义密钥可在单次请求覆盖服务端配置。

模型异常被归类为 model_quota_exhausted、model_authentication_failed、model_rate_limited、model_timeout 或 model_unavailable。超时、限流、连接/5xx 和无明确状态码的瞬态服务错误可重试；鉴权和额度错误直接失败。`asyncio.CancelledError` 始终传播，不会被重试或降级吞掉。

RelevancyAgent 和 AnalysisAgent 定义 Pydantic 输出模型并传入 `response_format`。`LLM_STRUCTURED_OUTPUT_MODE=json_schema` 时原样使用端点的原生 Pydantic/JSON Schema 能力；兼容模式 `json_object` 则使用原生 JSON object 参数，并把同一 Schema 注入最后一条用户消息。返回后仍执行严格 JSON 和 Pydantic 校验，不能只依赖供应商声明。

## 3. AnalysisAgent 契约

> 📎 相关代码：`api/agents/analysis_agent.py:14-407`。

AnalysisAgent 的 Pydantic 契约包含下列字段：

| 字段 | 含义 |
|---|---|
| is_sql_translatable | 是否已能依据当前 schema 生成 SQL |
| query_analysis、explanation | 分析与解释 |
| sql_query | 成功时应为单条 SQL；不可翻译时为空 |
| tables_used | 使用的表说明 |
| missing_information、ambiguities | 缺失信息与歧义 |
| table_descriptions、column_descriptions | 用于重探索的通用描述 |
| instructions_comments | 已应用、忽略或冲突的规则说明 |
| confidence | 被归一化到 0 到 1 |

分析提示词的优先级是 schema 与不可覆盖安全规则、数据库 user_rules 与业务指标上下文、请求 instructions、默认生产规则、记忆上下文。指标定义可以提供业务公式和口径，但不能覆盖 schema 中不存在的表或列。记忆只能帮助理解既有约定，不能覆盖 schema、规则、指令或指标。

提示词同时给出完整标准 JSON 示例，要求只输出一个 JSON 对象、禁止 Markdown/推理文本，并限制分析文本长度。请求错误和格式错误共用最多四次模型调用；格式错误会收到明确纠错消息。全部尝试仍失败时抛出安全的 `ResponseParseError`，Analysis 阶段报错且不会构造伪 SQL。

## 4. 其他契约

> 📎 相关代码：`api/agents/relevancy_agent.py:81-115`、`api/agents/follow_up_agent.py:31-79`、`api/agents/healer_agent.py:17-333`、`api/agents/response_formatter_agent.py:41-142`、`api/agents/utils.py:149-193`。

- RelevancyAgent 需要 status 和 reason，并使用 Pydantic 校验。全部请求/格式重试仍失败时降级为 On-topic；明确、合法的 Off-topic/Inappropriate 仍被拒绝。
- FollowUpAgent 期望不超过两句的澄清问题；模型调用失败时返回固定的通用澄清文案。
- HealerAgent 需要 sql_query。畸形或空 SQL 不会执行，计为本轮修复失败。
- ResponseFormatterAgent 将至多 50 行普通查询结果放入提示词，以控制 token 用量；它不改变原始 query_result 事件中的结果行。

旧调用方继续使用宽松 `parse_json_object`/`parse_response` fallback。需要纠错重试的 Agent 使用严格解析 API，要求完整响应的顶层就是一个对象，并显式区分“解析成功”和“使用 fallback”。

## 5. 提示词和输出不是安全边界

> 📎 相关代码：`api/core/pipeline.py:315-352`。

智能体提示词要求只使用候选 schema，并拒绝模糊写操作。它们仍是概率模型输出，因此编排器还执行标识符处理、破坏性 SQL 检测、确认和数据库执行限制。生产环境必须把真正的授权与只读策略放在数据库账号、网络和数据库策略中。
