# 09 配置、模型与错误处理

> 相关代码：.env.example、api/config.py、api/agents/utils.py、api/model_errors.py、api/routes/settings.py。

## 1. 配置读取
> 📎 相关代码：`api/config.py:237-322`、`api/__init__.py:5-12`、`api/index.py:28-52`。

api 包和 api.index 在导入应用前加载 .env。复制 .env.example 为本机 .env，填入真实值；不要提交 .env、源数据库密码或模型密钥。仓库 .gitignore 忽略 .env 和 .env.*，仅保留 .env.example。配置在 Python 模块导入时解析，修改后需要重启后端。

## 2. OpenAI-compatible 模型配置
> 📎 相关代码：`api/config.py:22-32`、`api/config.py:35-39`、`api/config.py:92-236`。

新配置不区分 DeepSeek、Qwen、OpenAI 或其他供应商。填写端点实际接受的模型原始 ID：

| 变量 | 是否必填 | 含义 |
|---|---|---|
| LLM_API_KEY | 调用模型时是 | 生成端点密钥 |
| LLM_BASE_URL | 调用模型时是 | 生成端点的 http 或 https 基地址 |
| LLM_MODEL | 调用模型时是 | 生成模型原始 ID |
| EMBEDDING_MODEL | 调用模型时是 | embedding 模型原始 ID |
| EMBEDDING_API_KEY | 否 | 空时复用 LLM_API_KEY |
| EMBEDDING_BASE_URL | 否 | 空时复用 LLM_BASE_URL |
| EMBEDDING_DIMENSIONS | 否 | 支持 dimensions 参数的端点可设置；变更后需重建向量 |
| EMBEDDING_BATCH_SIZE | 否，默认 10 | 每批 embedding 文本数 |
| LLM_SMALL_MODEL | 否 | Graphiti 的小模型；空时复用 LLM_MODEL |
| LLM_STRUCTURED_OUTPUT_MODE | 否，默认 json_object | json_object 或 json_schema |
| MEMORY_RERANKER | 否，当前仅 rrf | Graphiti 重排器选择 |

只要任意通用模型变量已设置，LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 和 EMBEDDING_MODEL 就必须完整。两个 Base URL 都必须是 http 或 https。项目内部自动添加 LiteLLM 的 openai 协议前缀，用户不要把供应商前缀拼入 LLM_MODEL 或 EMBEDDING_MODEL。

为兼容旧部署，config.py 可迁移 DeepSeek、DashScope、OpenAI 和 Ollama 的旧变量；新部署应只使用上述通用变量。其他旧 LLM_PROVIDER 或 EMBEDDING_PROVIDER 不会自动推断，会在启动时明确报错。

LITELLM_LOCAL_MODEL_COST_MAP 默认为 true，并在导入 LiteLLM 前设置，避免启动时联网下载模型价格表。它不是模型凭据。

## 3. 存储与运行边界
> 📎 相关代码：`api/config.py:365-421`。

| 变量 | 默认值 | 说明 |
|---|---:|---|
| NEO4J_URI、NEO4J_USER、NEO4J_PASSWORD | bolt://localhost:7687、neo4j、空 | Neo4j 连接 |
| NEO4J_MAX_POOL_SIZE | 50 | Neo4j 驱动连接池上限 |
| CHROMA_MODE | persistent | persistent 或 http |
| CHROMA_PATH | ./chroma_data | persistent 模式目录 |
| CHROMA_HOST、CHROMA_PORT | localhost、8000 | HTTP Chroma 地址 |
| SCHEMA_REEXPLORATION_ROUNDS | 3 | 最大 schema 重探索轮数 |
| VECTOR_TOP_K | 3 | 每条描述的向量召回数 |
| MAX_SCHEMA_TABLES | 30 | 重探索后送入模型的最大表数 |
| QUERY_MAX_ROWS | 1000 | 单次物化的最大结果行 |
| QUERY_TIMEOUT_SECONDS | 60 | 等待同步 SQL 执行的秒数 |
| SCHEMA_RETRIEVAL_TIMEOUT_SECONDS | 90 | Pipeline V2 首次 Schema/指标检索阶段的超时秒数 |
| FULL_SCHEMA_FALLBACK_MAX_TABLES | 20 | 向量召回为空时允许加载完整 Schema 的小库最大表数；超过阈值将快速返回检索失败 |
| ANALYSIS_TIMEOUT_SECONDS | 90 | Pipeline V2 Analysis 单次外层预算下限；运行时会扩展到足以覆盖完整模型重试周期 |
| RESPONSE_TIMEOUT_SECONDS | 60 | Pipeline V2 自然语言回答格式化阶段的超时秒数 |
| LLM_REQUEST_TIMEOUT_SECONDS | 60 | 一次 LLM 调用的硬超时 |
| RELEVANCY_TIMEOUT_SECONDS | 20 | 单次相关性模型请求超时；外层预算自动覆盖完整重试周期 |
| RELEVANCY_MAX_TOKENS | 256，最小 64 | 相关性生成 token 上限 |
| RELEVANCY_DISABLE_THINKING | true | 仅 Qwen3 原始模型 ID 时附加关闭思考参数 |
| EMBEDDING_REQUEST_TIMEOUT_SECONDS | 30 | embedding 请求超时 |
| MEMORY_SEARCH_TIMEOUT_SECONDS | 15 | 本次查询等待记忆的秒数 |

`QUERY_TIMEOUT_SECONDS` 只约束 SQL 执行；Pipeline V2 的 Schema 检索、Analysis 和 Response 各自使用对应的阶段预算。模型重试为一次初始调用加三次重试，退避 1、2、4 秒；因此默认 Analysis 最坏单次模型周期为 `4 × 60 + 7 = 247` 秒，默认 Relevancy 为 `4 × 20 + 7 = 87` 秒。Legacy 与 V2 的 Relevancy、V2 的 Analysis 外层预算会至少覆盖该周期。应用层超时是返回边界。

## 4. 指标、历史与记忆
> 📎 相关代码：`api/config.py:417-437`、`api/config.py:449-456`。

| 变量 | 默认值 | 说明 |
|---|---:|---|
| METRICS_ENABLED | false | 是否在查询时检索业务指标；.env.example 将其示例设为 true |
| METRIC_TOP_K | 5 | 指标向量召回数 |
| METRIC_IMPORT_MAX_BYTES | 20971520 | 原始指标文件最大字节数 |
| METRIC_IMPORT_MAX_EXTRACTED_CHARS | 500000 | 解析后文本最大字符数 |
| QUERY_RESULTS_PATH | ./query_results | CSV 结果目录 |
| QUERY_HISTORY_PREVIEW_ROWS | 20 | 历史详情预览行数 |
| QUERY_HISTORY_LIMIT | 200 | 历史列表最大记录数 |
| MEMORY_TTL_SECONDS | 空 | 为空时不按年龄清理查询记忆 |
| MEMORY_CLEANUP_INTERVAL_SECONDS | 3600 | 已读取但当前没有独立定时器；清理在带记忆的查询后执行 |

## 5. 服务端与认证
> 📎 相关代码：`api/config.py:441-443`、`api/routes/auth.py:27-73`、`api/app_factory.py:126-189`、`api/core/pipeline.py:94-97`、`api/auth/oauth_handlers.py:16-50`。

| 变量 | 说明 |
|---|---|
| FASTAPI_SECRET_KEY | SessionMiddleware 密钥；生产环境必须替换为高熵秘密 |
| SESSION_HTTPS_ONLY | 生产 HTTPS 反向代理下应设为 true |
| EMAIL_AUTH_ENABLED | 开启邮箱密码注册和登录 |
| GENERAL_PREFIX | 公共演示图前缀 |
| ORGANIZATIONS_GRAPH | 用户、身份、Token 和用量节点的图名，默认 Organizations |
| FASTAPI_DEBUG、HOST、PORT | 仅 api.index 的直接启动入口读取 |
| GOOGLE_CLIENT_ID、GOOGLE_CLIENT_SECRET | 可选 Google OAuth |
| GITHUB_CLIENT_ID、GITHUB_CLIENT_SECRET | 可选 GitHub OAuth |
| OAUTH_BASE_URL | 可选的 OAuth 回调基地址 |
| GOOGLE_TAG_MANAGER_ID | 可选的前端模板全局变量 |

## 6. 前端环境变量
> 📎 相关代码：`app/.env.example:1-3`、`app/vite.config.ts:4-21`。

app/.env.example 只允许浏览器可见、非敏感的 Vite 变量：

| 变量 | 默认 | 用途 |
|---|---|---|
| VITE_API_BASE_URL | /api/v1 | 浏览器 API 基路径 |
| VITE_DEV_PROXY_TARGET | http://127.0.0.1:5000 | Vite 开发服务器的 /api 代理目标 |

绝不能把模型 API Key、Neo4j 密码、源数据库密码或服务端 Session 密钥放入 app 的环境文件。Vite 会把以 VITE_ 开头的值编译进浏览器产物。

## 7. 错误契约与降级
> 📎 相关代码：`api/model_errors.py:4-90`、`api/core/errors.py:4-13`、`api/agents/utils.py:84-130`、`api/routes/graphs.py:38-72`、`api/routes/settings.py:40-128`。

| 场景 | 当前处理 |
|---|---|
| 模型限流、超时、连接/5xx | 归类为稳定 ModelServiceError，最多重试三次，退避 1/2/4 秒 |
| 模型鉴权、额度错误 | 确定性错误，不做无效重试 |
| 相关性请求或格式最终失败 | 降级为 On-topic 并继续 Analysis；Trace 标记 fail-open/degraded |
| Analysis 请求或格式最终失败 | 抛出稳定错误，停止后续 SQL 阶段，不构造伪 SQL |
| schema 向量召回失败 | 返回空候选，后续 AnalysisAgent 可追问 |
| 指标检索失败 | 返回空指标上下文，主查询继续 |
| 记忆初始化或检索失败 | 本次不使用记忆，主查询继续 |
| SQL 首次执行失败 | HealerAgent 最多三次修复；仍失败则 error 事件 |
| 源库 schema 刷新失败 | 原 SQL 的结果保持，schema_refresh 报失败；源库 DDL 不回滚 |
| HTTP 流中未捕获异常 | 路由记录内部日志，客户端收到通用 error 事件 |

日志不应记录模型密钥、数据库密码、完整供应商错误正文或未净化的用户输入。设置验证接口不会保存用户提交的密钥。
