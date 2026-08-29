# Agents 模块

本目录包含 Text2SQL 编排器使用的五个智能体，以及统一的 LiteLLM 调用与 JSON 解析工具。运行契约详见 docs/06-agents.md。

| 模块 | 类 | 异步主方法 | 作用 |
|---|---|---|---|
| analysis_agent.py | AnalysisAgent | get_analysis | 根据 schema、规则、指标和记忆生成 SQL 或缺失信息 |
| relevancy_agent.py | RelevancyAgent | get_answer | 判断问题是否属于数据库可处理范围 |
| follow_up_agent.py | FollowUpAgent | generate_follow_up_question | 对无法翻译的问题生成简短澄清问题 |
| healer_agent.py | HealerAgent | heal_and_execute | 生成修复 SQL 并调用外部执行函数重试 |
| response_formatter_agent.py | ResponseFormatterAgent | format_response | 将 SQL 返回行转换为面向用户的答案 |
| utils.py | BaseAgent、run_completion、parse_json_object、parse_response | run_completion | 统一模型调用、超时、错误分类和结构化响应 fallback |

不存在 TaxonomyAgent 模块。

## 调用约定

AnalysisAgent、RelevancyAgent 和 FollowUpAgent 以问题历史、结果历史、可选 custom_api_key、可选 custom_model 构造。所有主方法均须 await。ResponseFormatterAgent 的构造参数相同但均可省略。HealerAgent 接收最大修复次数，其执行函数可为同步函数；heal_and_execute 会在线程中执行它。

run_completion 使用服务端统一的 OpenAI-compatible 配置。单次 custom_model 和 custom_api_key 只覆盖该次调用，不改变服务端默认配置。LiteLLM 内部重试保持关闭；应用层对瞬态错误执行一次初始调用和最多三次重试，退避 1、2、4 秒。Relevancy/Analysis 使用 Pydantic `response_format`、严格解析和纠错反馈；其他旧调用方仍可使用宽松 parse fallback。

## 添加新智能体

新智能体应：

1. 复用 run_completion，不直接调用供应商 SDK；
2. 定义明确的输出契约和安全 fallback；
3. 不把提示词输出视为权限控制；
4. 在 docs/06-agents.md、tests 和调用方中同步登记；
5. 避免让同步 I/O 运行在 FastAPI 事件循环中。
