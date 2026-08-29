# 01 项目概述与当前架构

> 本文依据当前 api、app 和 tests 目录中的实现整理。代码与自动化测试是运行行为的最终依据；设计变化应在同一变更中同步更新本文档集。

## 1. 项目定位

> 📎 相关代码：`api/app_factory.py:126-189`、`api/config.py:329-568`。

QueryWeaver-NG 是一个面向关系型数据库的 Text2SQL 工作台。用户连接数据库、选择已加载的 schema 图后，以自然语言提问；后端检索相关 schema 与业务指标、生成 SQL、执行查询，并把结果以流式事件返回。

当前支持：

- PostgreSQL、MySQL、Snowflake 的 schema 加载与查询；
- Neo4j 保存 schema、指标、查询历史和 Graphiti 长期记忆图；
- Chroma 保存 schema 表/列、查询记忆和业务指标的向量；
- 邮箱密码认证、Cookie 会话或 Bearer Token 认证；
- React/Vite 前端，生产构建由 FastAPI 同源托管；
- 业务指标文件的导入、人工审核、发布、检索与上下文注入；
- 成功查询的历史记录与 CSV 下载。

## 2. 运行边界

> 📎 相关代码：`api/app_factory.py:126-189`、`api/routes/auth.py:751-786`。

| 边界 | 当前实现 |
|---|---|
| Web API | 稳定前缀为 /api/v1；旧根路径仍保留为不出现在 OpenAPI 中的兼容入口 |
| 认证 | 邮箱 Cookie 会话与 Bearer Token；Google/GitHub OAuth 代码仍存在，但只有配置齐全时才启用 |
| 模型 | 统一使用 OpenAI-compatible Chat Completions 与 Embeddings 端点 |
| 数据源 | PostgreSQL、MySQL、Snowflake |
| 图存储 | 单个 Neo4j 数据库，以 graph_id 做逻辑隔离 |
| 向量存储 | Chroma persistent 或 HTTP 模式，以 metadata 过滤隔离 |
| 源库权限 | 应为只读数据库账号；应用层的 SQL 检查不能代替源库权限控制 |

## 3. 主要模块

| 模块 | 职责 |
|---|---|
| api/app_factory.py | FastAPI 工厂、生命周期、静态资源、会话与 CSRF 中间件 |
| api/config.py | 环境配置、模型适配、超时与提示词 |
| api/routes | 认证、数据库连接、图、指标、历史、令牌和设置 API |
| api/core/text2sql.py | Text2SQL 编排、流式事件、执行、自动修复与刷新 |
| api/graph.py | 表/列描述改写、向量召回、图扩展和 schema 合并 |
| api/loaders | 三种数据库的 schema 读取、样例值采集和 SQL 执行 |
| api/storage | Neo4j 与 Chroma 适配器，以及 schema 的准备/提交流程 |
| api/agents | 相关性、分析、追问、SQL 修复和结果表达智能体 |
| api/memory | Graphiti 长期记忆与 Chroma 查询记忆 |
| api/metrics | 指标文件解析、LLM 提取、审核发布、双存储和检索 |
| api/history | 成功查询的 Neo4j 元数据与本地 CSV 文件 |
| app | 浏览器工作台 |

## 4. 请求主路径

> 📎 相关代码：`api/core/text2sql.py:256-783`、`api/core/pipeline.py:71-180`、`api/graph.py:277-340`。

1. 用户通过数据库发现接口提交服务器凭据，选择数据库后由加载器提取 schema。
2. schema 的表、列、关系写入 Neo4j；表和列描述的 embedding 写入 Chroma。
3. 用户向 /api/v1/graphs/{graph_id} 发送对话请求。
4. 编排器读取数据库上下文，先完成相关性判断；通过后并发执行 schema 检索和可选指标检索。
5. 可选的长期记忆在 schema 检索完成后初始化和读取。AnalysisAgent 据此生成 SQL，必要时进行有界 schema 重探索。
6. 对 SQL 自动补充必要的标识符引号，识别危险操作。只读 SQL 直接执行；写操作要求显式确认，演示图禁止写操作。
7. 执行失败时 HealerAgent 最多尝试三次修复。成功结果可触发 schema 刷新、结果表达、记忆落盘和历史 CSV 保存。

## 5. 浏览器工作台

> 📎 相关代码：`app/src/App.tsx:22-83`、`app/src/components/QueryView.tsx:6-45`、`app/src/components/DatabaseView.tsx:16-79`、`app/src/components/SchemaGraphView.tsx:6-24`、`app/src/components/MetricGraphView.tsx:6-32`。

app 是 React、TypeScript 与 Vite 应用。它有六个常驻页面：数据问答、数据源、指标知识、Schema 图谱、指标图谱和历史查询。App 使用 hidden 属性切换页面而不是卸载组件，因此用户从其他页面返回数据问答时，已收到的 SQL、事件与示例行仍保留。

当前问答界面是单次提问视图：每次提交向后端发送只含当前问题的 chat 列表，并在新问题开始时清空上一轮事件；它不是跨多次提交的完整多轮会话编辑器。页面展示流中的最终 SQL、自然语言回答和 query_result 的前 20 行。

数据源页面以表单选择 PostgreSQL、MySQL 或 Snowflake，先发现数据库再选择目标库。密码只保留在浏览器页面内存、不会写入浏览器存储；成功加载后前端会清空密码字段，但服务端仍会按 02 文档所述保存连接串以支持后续查询和刷新。

Schema 图谱由图数据 API 返回的表与外键在浏览器 Canvas 中绘制。指标图谱由已发布指标 API 返回的 Metric、MetricCaliber 和 referenced_columns 在浏览器端投影绘制；它不是直接渲染 Neo4j 的 USES 边。

## 6. 关键运行特性

> 📎 相关代码：`api/core/text2sql.py:256-783`、`api/app_factory.py:110-125`、`api/storage/chroma_store.py:23-164`、`api/core/pipeline.py:71-97`、`api/memory/scope.py:10-23`、`api/core/pipeline.py:315-369`、`api/sql_utils/sql_sanitizer.py:7-152`。

### 6.1 异步与阻塞 I/O

> 📎 相关代码：`api/core/text2sql.py:256-783`、`api/app_factory.py:110-125`、`api/storage/chroma_store.py:23-164`。

Neo4j 使用异步驱动，LiteLLM 使用原生异步 acompletion。Chroma、数据库驱动、schema 提取和 SQL 执行是同步接口，均由 asyncio.to_thread 隔离。应用层超时是响应边界，不保证能强行取消已经进入数据库驱动或工作线程的调用。

### 6.2 多租户与命名

> 📎 相关代码：`api/core/pipeline.py:71-97`、`api/memory/scope.py:10-23`。

私有数据库的实际图标识为用户标识加数据库标识的命名空间；客户端只使用未加前缀的 graph_id。所有 schema/指标检索必须以完整 graph_id 过滤，查询历史还额外以 user_id 过滤。公共演示图使用 GENERAL_PREFIX，读取时可见但不允许破坏性操作。

### 6.3 安全模型

> 📎 相关代码：`api/core/pipeline.py:315-369`、`api/sql_utils/sql_sanitizer.py:7-152`。

应用层用 sqlglot 识别非只读语句、未知或无法解析 SQL 以及 MySQL 可执行注释，并要求确认。该机制无法识别形如 SELECT mutating_function() 的副作用，因此生产环境仍必须使用最小权限、只读账号或数据库侧只读事务。

## 7. 文档阅读顺序

建议先阅读 02 存储、03 schema、04 检索和 05 编排；接着按需要阅读 06 智能体、07 记忆、08 API、09 配置、10 测试和 11 指标。12 记录第一轮整改的已实施范围与遗留边界。
