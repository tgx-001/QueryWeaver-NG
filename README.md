# QueryWeaver-NG

QueryWeaver-NG 是一个全栈 Text2SQL 工作台：它将关系 schema 存入 Neo4j、语义向量存入 Chroma，通过多智能体编排生成和执行 SQL，并支持业务指标、查询历史、CSV 下载和图可视化。

当前支持 PostgreSQL、MySQL 和 Snowflake；模型层统一使用 OpenAI-compatible 接口，因此 DeepSeek、Qwen 等兼容端点只需要提供 API Key、Base URL 和模型原始 ID。

完整的当前设计、API、配置与测试说明见 [docs/README.md](docs/README.md)。

P0 foundation 的请求 Trace、SQL Governance 和离线评测 CLI 入口见 [docs/20-p0-foundation-implementation.md](docs/20-p0-foundation-implementation.md)。

## 快速开始

1. 安装依赖：

    uv sync --all-extras

2. 复制并填写配置：

    Copy-Item .env.example .env

至少填写 NEO4J_PASSWORD、LLM_API_KEY、LLM_BASE_URL、LLM_MODEL 和 EMBEDDING_MODEL。Embedding 的 API Key 与 Base URL 留空时复用生成端点配置。

3. 启动 Neo4j；Chroma 默认会持久化到 ./chroma_data。启动后端：

    uv run uvicorn api.index:app --host 0.0.0.0 --port 5000

浏览器使用 /api/v1，生产前端构建存在时由后端同源提供。开发前端时，在 app 目录执行 npm install 和 npm run dev。

## 主要能力

- 结构化连接发现与 schema 加载；
- Chroma 向量召回与 Neo4j 关系扩展；
- 相关性检查、动态 schema 重探索、SQL 自动修复；
- 写操作确认、演示图只读、结果行限制；
- 邮箱登录、Cookie CSRF 与 Bearer Token；
- 业务指标文件的审核发布和口径注入；
- 成功查询的历史记录、结果前 20 行预览和 CSV 下载。

## 测试

    uv run pytest tests/unit -m unit
    uv run pytest tests/integration -m integration
    uv run pytest
    uv run pylint api queryweaver_ng

真实模型和数据库的全链路验收步骤见 [docs/10-testing-milestones.md](docs/10-testing-milestones.md)。
