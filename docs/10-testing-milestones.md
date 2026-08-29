# 10 测试、验证与当前交付状态

> 相关代码：tests、pyproject.toml、app。

## 1. 测试配置

> 📎 相关代码：`pyproject.toml:75-91`、`tests/conftest.py:59-76`。

项目要求 Python 3.12 或更高版本。pytest 由 pyproject.toml 配置：

- 测试根目录为 tests；
- asyncio_mode 为 auto；
- 严格 marker；
- 支持 unit、integration、slow 三个 marker。

当前 tests 下有 21 个 Python 测试模块，覆盖模型配置、存储、schema 加载、检索、编排、记忆、指标、历史、认证和 API 集成。参数化后，全量 pytest 的最近一次验证结果为 127 passed，另有 1 条 warning。

## 2. 常用命令

> 📎 相关代码：`pyproject.toml:75-106`、`app/package.json:6-9`、`Makefile`。

使用已安装全部依赖的环境执行：

- uv sync --all-extras
- uv run pytest tests/unit -m unit
- uv run pytest tests/integration -m integration
- uv run pytest
- uv run pylint api queryweaver_ng

前端生产构建在 app 目录执行 npm run build。真实数据库、Neo4j、Chroma 和模型端点的全链路验证依赖本机 .env 与外部服务，不应把真实密钥写入测试代码或提交物。

## 3. 回归测试重点

> 📎 相关代码：`tests/unit/test_model_configuration.py:33-368`、`tests/integration/test_storage_sync.py:43-95`、`tests/integration/test_replanning_loop.py:112-268`、`tests/unit/test_memory_scope.py:12-88`。

| 领域 | 至少验证的行为 |
|---|---|
| 模型配置 | 通用 OpenAI-compatible 配置、独立 embedding、旧变量迁移、非法配置 fail-fast、LiteLLM 调用参数 |
| 存储 | graph_id 与 user_id 隔离、四个 Chroma 集合、删除/刷新范围、向量与图读写 |
| Schema | PostgreSQL/MySQL/Snowflake 检测、结构化连接编码、刷新保留旧快照直到 prepare 成功 |
| 检索与重规划 | 描述改写、向量召回、图扩展、无进展退出、表预算和轮次元数据 |
| 编排 | 相关性硬超时、模型错误分类、破坏性确认、线程化 SQL 执行、Healer、DDL 刷新、行截断 |
| 记忆 | group_id 与 Chroma 过滤器隔离、不可用时降级、后台清理 |
| 指标 | 文件类型/大小校验、预览编辑、发布、口径模型、向量检索与上下文格式化 |
| 历史 | 成功 SQL 的 CSV、预览、所有权过滤、下载路径校验和公式注入防护 |
| API/前端 | Cookie + CSRF、Bearer Token、流式事件解析、图和历史页面状态 |

## 4. 手工全链路验收

> 📎 相关代码：`tests/e2e_real.py:7-35`、`app/package.json:6-9`、`app/src/App.tsx`。

在隔离的测试库中完成以下步骤：

1. 启动 Neo4j 和 Chroma，配置模型生成与 embedding 端点。
2. 注册/登录，使用结构化界面发现并加载一个 PostgreSQL、MySQL 或 Snowflake 数据库。
3. 打开 schema 图，确认表、列和关系返回。
4. 执行一个只读问题，确认 Step 1 到最终响应、SQL、结果前 20 行和历史 CSV。
5. 执行一个确实缺表的问题，确认至少一轮 schema_reexploration 或明确追问。
6. 使用一个错误 SQL 场景验证 healing_success 或 healing_failed。
7. 在专用测试数据库验证写操作先要求确认；绝不在生产库做该测试。
8. 上传业务指标文件，审核发布后检查相应问题使用指标口径。
9. 验证刷新与删除，并检查私有用户之间不可串读。

## 5. 目前已实现的整改项

> 📎 相关代码：`api/core/text2sql.py:256-783`、`api/storage/storage_sync.py:203-312`、`api/model_errors.py:4-90`、`docs/12-review-remediation-round-1.md`。

第一轮整改中已落地的核心项目包括：统一 OpenAI-compatible 模型接口、显式模型错误分类、先准备后替换的 schema 刷新、同步 I/O 线程隔离、结果行数限制、Graphiti/查询记忆作用域、指标第四向量集合、成功查询历史和 CSV、安全的邮箱注册确认密码，以及前端的数据库连接、图与历史功能。

仍需在每次发布前根据实际部署执行真实端点冒烟测试，尤其是 Graphiti 版本兼容性、源数据库权限、反向代理 HTTPS/CSRF 和模型供应商的结构化输出能力。
