# 08 HTTP API、流式事件与历史结果

> 相关代码：api/app_factory.py、api/routes、api/core/text2sql.py、api/history。

## 1. API 约定

> 📎 相关代码：`api/app_factory.py:126-189`（create_app 路由注册与中间件装配）、`api/app_factory.py:39-47`（SecurityMiddleware）、`api/app_factory.py:58-106`（CSRFMiddleware）、`api/app_factory.py:174-181`（/health 入口）、`api/routes/meta.py:20-22`（/version 入口）。

新客户端使用 /api/v1 前缀。应用仍注册未出现在 OpenAPI 中的根路径兼容入口，新的前端和集成不应依赖它们。

health、version、auth-status、注册、登录和注销是公开的会话/元数据入口；数据源、图、指标、历史、令牌和设置接口要求已登录的 Cookie 会话或 Authorization: Bearer Token。使用 Cookie 对非安全方法发送请求时，客户端须将 csrf_token Cookie 的值放入 x-csrf-token 请求头；登录、注册、MCP 和 Bearer Token 请求不走这一检查。

应用在生产构建存在时将 app/dist/assets 挂到 /assets，并由根认证页面提供前端入口。/health 返回 Neo4j 已通过生命周期校验以及 Chroma heartbeat 状态。

## 2. 认证与令牌

> 📎 相关代码：`api/routes/auth.py:240-336`（email_signup）、`api/routes/auth.py:339-419`（email_login）、`api/routes/auth.py:694-721`（auth_status）、`api/routes/auth.py:726-748`（logout）、`api/routes/auth.py:55-57`（_is_email_auth_enabled）、`api/routes/tokens.py:32-76`（generate_token）、`api/routes/tokens.py:82-111`（list_tokens）、`api/routes/tokens.py:117-156`（delete_token）。

| 方法与路径 | 请求或作用 | 说明 |
|---|---|---|
| POST /api/v1/signup/email | firstName、lastName、email、password、confirmPassword | 邮箱注册；密码至少 8 字符，确认密码必须一致 |
| POST /api/v1/login/email | email、password | 邮箱登录并设置 api_token Cookie |
| GET /api/v1/auth-status | 无 | 返回当前认证状态和可用认证方式 |
| GET 或 POST /api/v1/logout | 无 | 清理登录状态 |
| POST /api/v1/tokens/generate | 无 | 为当前用户生成 API Token |
| GET /api/v1/tokens/list | 无 | 列出令牌的末四位和创建时间 |
| DELETE /api/v1/tokens/{token_id} | token_id 为末四位 | 删除一个 API Token |

Google 与 GitHub 认证路由仍存在，但仅在对应 client id 和 secret 均配置时启用。邮箱认证由 EMAIL_AUTH_ENABLED 控制。

## 3. 数据库与图 API

> 📎 相关代码：`api/routes/database.py:28-40`（discover_database_names）、`api/routes/database.py:46-62`（connect_database）、`api/routes/graphs.py:91-97`（list_graphs）、`api/routes/graphs.py:107-128`（get_graph_data）、`api/routes/graphs.py:181-227`（query_graph）、`api/routes/graphs.py:232-277`（confirm_destructive_operation）、`api/routes/graphs.py:282-301`（refresh_graph_schema）、`api/routes/graphs.py:306-328`（delete_graph）、`api/routes/graphs.py:338-349`（get_graph_user_rules）、`api/routes/graphs.py:354-376`（update_graph_user_rules）。

| 方法与路径 | 作用 |
|---|---|
| POST /api/v1/database/discover | 接收 database_type、host/port 或 Snowflake account/warehouse、username、password，返回可选择数据库列表 |
| POST /api/v1/database | 接收结构化数据库连接信息和 database，流式加载 schema；旧的 url 单字段载荷仍兼容 |
| GET /api/v1/graphs | 返回当前用户私有图和可见演示图 |
| GET /api/v1/graphs/{graph_id}/data | 返回 {nodes, links}，供 schema 图可视化 |
| POST /api/v1/graphs/{graph_id} | 接收 ChatRequest，执行 Text2SQL 流 |
| POST /api/v1/graphs/{graph_id}/confirm | 接收 ConfirmRequest，执行已确认的破坏性 SQL 流 |
| POST /api/v1/graphs/{graph_id}/refresh | 流式刷新 schema |
| DELETE /api/v1/graphs/{graph_id} | 删除私有数据库的 schema、指标和记忆；不允许删除演示图 |
| GET 或 PUT /api/v1/graphs/{graph_id}/user-rules | 读取或保存该数据库的业务 SQL 规则 |

结构化数据库请求的 database_type 只能是 postgresql、mysql 或 snowflake。MySQL 与 PostgreSQL 要求 host；Snowflake 要求 account 和 warehouse。端口缺省时分别为 3306 与 5432。

## 4. 业务指标 API

> 📎 相关代码：`api/routes/metrics.py:85-120`（upload_metric_document）、`api/routes/metrics.py:129-131`（get_metric_imports）、`api/routes/metrics.py:140-147`（get_metric_import_preview）、`api/routes/metrics.py:156-170`（update_metric_import）、`api/routes/metrics.py:179-188`（publish_metric_import_preview）、`api/routes/metrics.py:196-203`（remove_metric_import）、`api/routes/metrics.py:212-214`（get_published_metrics）、`api/routes/metrics.py:223-229`（update_published_metric）、`api/routes/metrics.py:237-243`（remove_published_metric）。

这些路由都以 /api/v1/graphs/{graph_id} 开头，要求私有、已存在的数据库：

| 方法与尾路径 | 作用 |
|---|---|
| POST /metric-imports | 上传 md、txt、csv、pdf、docx 或 xlsx，创建指标预览批次 |
| GET /metric-imports | 列出导入批次 |
| GET /metric-imports/{import_id} | 获取带指标预览的批次 |
| PUT /metric-imports/{import_id} | 修改未发布的预览 |
| POST /metric-imports/{import_id}/publish | 将预览写入正式指标双存储 |
| DELETE /metric-imports/{import_id} | 删除未发布预览；已发布批次保留审计 |
| GET /metrics | 列出已发布指标 |
| PUT /metrics/{metric_name} | 直接创建或更新一个指标 |
| DELETE /metrics/{metric_name} | 删除指标及其 Chroma 向量 |

上传限制由 METRIC_IMPORT_MAX_BYTES 和 METRIC_IMPORT_MAX_EXTRACTED_CHARS 决定。发布前的预览是持久化的，但尚未参与查询检索。

## 5. 查询历史 API

> 📎 相关代码：`api/routes/history.py:20-31`（get_history）、`api/routes/history.py:36-45`（get_history_item）、`api/routes/history.py:50-66`（download_history_csv）、`api/history/service.py:57-102`（save_query_history）、`api/routes/graphs.py:38-71`（_serialize_pipeline，路由层写历史条件）。

| 方法与路径 | 作用 |
|---|---|
| GET /api/v1/history | 返回当前用户的成功查询；可用 graph_id 查询参数筛选 |
| GET /api/v1/history/{history_id} | 返回一条记录及 preview |
| GET /api/v1/history/{history_id}/download | 下载结果 CSV |

路由层仅在最终结果有效、没有 error_message、SQL 非空且不处于等待确认状态时写入历史。CSV 在 QUERY_RESULTS_PATH 下按用户哈希目录保存，HTTP 下载会校验路径仍位于该根目录。preview 最多包含 QUERY_HISTORY_PREVIEW_ROWS 行，默认 20。

当前取消确认的操作会产生 is_valid=true 的最终结果，路由层可能将它记入历史，即使 SQL 没有执行。客户端不能仅以历史记录存在推断写操作已执行，应以 operation_cancelled 事件和结果行判断。这是现有行为限制。

## 6. 设置与元数据

> 📎 相关代码：`api/routes/settings.py:40-128`（validate_api_key）、`api/routes/meta.py:20-22`（get_version）。

- POST /api/v1/settings/validate-api-key：验证一次 OpenAI-compatible 端点，不持久化请求中的密钥；返回 400、401、429、502 或 504 的稳定错误信息。
- GET /api/v1/version：返回应用版本。

## 7. 流式协议

> 📎 相关代码：`api/routes/graphs.py:38-71`（_serialize_pipeline 分隔符拼接）、`api/core/pipeline.py:32`（MESSAGE_DELIMITER）、`api/core/text2sql.py:256-783`（run_query 事件生成）。

数据库连接、查询、确认和刷新接口返回多个 JSON 对象，每个对象后接固定分隔符 |||FALKORDB_MESSAGE_BOUNDARY|||。尽管 media type 是 application/json，整个响应体不是单个 JSON 文档；客户端必须用流式解码器按分隔符累积、解析和忽略空片段。

常见事件：

| type | 关键字段 | 含义 |
|---|---|---|
| reasoning_step | message、final_response 可选 | 连接、相关性、检索、执行或表达进度 |
| final_result | success、message | 数据库连接或手工刷新成功 |
| error | message、error_code 可选、final_response 可选 | 可展示的失败 |
| followup_questions | message、missing_information、ambiguities | 跑题或无法生成 SQL 时的追问 |
| schema_reexploration | round、num_new_tables、new_tables、message | 一轮 schema 补查 |
| sql_query | data、conf、miss、amb、exp、is_valid | 最终分析产生的 SQL |
| destructive_confirmation | sql_query、operation_type、message | 等待用户确认 |
| operation_cancelled | message | confirmation 不是 CONFIRM |
| query_result | data | SQL 返回的行 |
| result_truncated | row_limit、message | 超过 QUERY_MAX_ROWS |
| healing_success 或 healing_failed | attempts 及 SQL 或 final_error | 自动 SQL 修复结果 |
| schema_refresh | refresh_status、message | DDL 后 schema 刷新结果 |
| ai_response | message | 面向用户的最终回答 |

所有事件字段都可能随功能增强增加新键。客户端应以 type 为主分支，容忍未知字段和新增事件类型。
