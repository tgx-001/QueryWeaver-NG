# 12 第一轮代码审查整改记录

> 状态：已实施。本文记录该轮整改的实际落地结果与当前已知边界，不替代其他模块文档中的运行契约。

## 1. 整改目标

第一轮审查聚焦 Text2SQL 的隔离性、外部 I/O、schema 刷新、模型错误、结果资源限制和前端可用性。实现后的基线以 api、app、tests 和本轮文档同步为准。

## 2. 已落地项目

> 📎 相关代码：`api/core/text2sql.py:256-781`、`api/storage/storage_sync.py:203-312`、`api/model_errors.py:4-90`、`api/agents/healer_agent.py:17-333`、`api/history/service.py:57-102`。

| 项目 | 当前实现 |
|---|---|
| 模型提供商适配 | 生成与 embedding 统一为 OpenAI-compatible Key、Base URL、模型名；保留有限旧变量迁移 |
| 模型失败 | 统一分类额度、鉴权、限流、超时和不可用错误；相关性阶段失败为关闭式失败 |
| Schema 刷新 | 先完成描述与 embedding 准备，再删除旧 schema 快照并提交新载荷 |
| 阻塞 I/O | Chroma、源库 schema 提取与 SQL 执行进入 asyncio.to_thread；LiteLLM 使用原生异步调用 |
| SQL 执行 | QUERY_MAX_ROWS、QUERY_TIMEOUT_SECONDS、QueryRows 截断元数据和 result_truncated 事件 |
| 自动修复 | 首次 SQL 失败后最多三轮 Healer，修复 SQL 仍在线程执行，并拒绝自动执行破坏性 SQL |
| 记忆隔离 | Graphiti group_id 与 Chroma graph_id、user_id 双过滤；无 Graphiti/模型配置时软禁用 |
| 历史结果 | 成功最终 SQL 写 QueryHistory，并将结果写入带公式注入防护的 CSV |
| 指标层 | 第四 Chroma 集合、文件安全解析、预览审核、发布、检索和口径注入 |
| Web 安全 | 邮箱注册确认密码、Cookie 会话、双提交 CSRF、HSTS 和稳定 /api/v1 接口 |

## 3. 验证基线

> 📎 相关代码：`pyproject.toml:75-106`、`tests/integration/test_remediation_round_1.py:1-119`、`app/package.json:6-10`、`Makefile:18-19`。

本轮代码验证已覆盖新增模型配置、存储与编排回归。最近完整 pytest 结果为 127 passed，另有 1 条 warning；后端 pylint 为 10.00/10，前端生产构建通过。真实数据库、真实模型端点和部署代理仍须在目标环境中单独冒烟验证。

## 4. 当前已知边界

下列行为是当前实现的事实，应在后续迭代中作为改进候选：

1. Neo4j 与 Chroma 没有分布式事务；部分提交后依靠刷新或重建恢复索引。
2. Database.url 在 Neo4j 保存源连接串，部署必须按秘密数据保护它。
3. MEMORY_CLEANUP_INTERVAL_SECONDS 尚未驱动独立定时任务；清理在带记忆的查询完成后运行。
4. 删除数据库当前不删除 QueryHistory 节点或历史 CSV；历史仍可能显示已删除数据库的记录。
5. 指标 upsert 不会自动清除旧口径和 USES 关系；全量替换需先删除旧指标。
6. 流式接口使用 JSON 对象加分隔符，media type 为 application/json，但响应整体不是单个 JSON 文件。
7. SQL AST 检查无法可靠判断 SELECT 形式的带副作用函数；数据库账户权限仍是最终控制。
8. 取消确认的写操作可能被历史持久化逻辑记录为有效最终结果；历史记录不等于已执行证明。

## 5. 后续验收建议

每次涉及模型、加载器、存储或前端状态的修改，至少执行全量 pytest、pylint、前端 build，并在隔离测试数据库上覆盖登录、连接发现、加载、图可视化、只读查询、历史 CSV、指标发布、写操作确认和删除流程。

