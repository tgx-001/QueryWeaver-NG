# 03 Schema 提取、连接发现与双存储写入

> 相关代码：api/core/connection_discovery.py、api/core/schema_loader.py、api/loaders、api/storage/storage_sync.py。

## 1. 支持的数据源

> 📎 相关代码：`api/core/connection_discovery.py:15-73`、`api/loaders/postgres_loader.py:30-611`、`api/loaders/mysql_loader.py:31-577`、`api/loaders/snowflake_loader.py:35-712`、`api/routes/database.py:21-25`。

| 类型 | 结构化连接字段 | 默认端口 | 加载器 |
|---|---|---:|---|
| PostgreSQL | host、port、username、password、database | 5432 | postgres_loader.py |
| MySQL | host、port、username、password、database | 3306 | mysql_loader.py |
| Snowflake | account、warehouse、可选 role、username、password、database、schema_name | 无 | snowflake_loader.py |

浏览器首选两步式结构化连接：

1. POST /api/v1/database/discover 验证服务器凭据并返回可访问的数据库名；
2. POST /api/v1/database 提交所选数据库，服务端安全编码为连接串并流式加载 schema。

POST /database 仍可接受只含 url 的旧载荷以兼容历史客户端，但新客户端不应依赖它。服务端允许的 URL scheme 是 postgresql、postgres、mysql 和 snowflake。

## 2. 连接发现

> 📎 相关代码：`api/core/connection_discovery.py:74-133`、`api/routes/database.py:28-41`。

发现调用同步驱动，但由 asyncio.to_thread 执行，并使用 30 秒应用层超时：

- PostgreSQL 连接 postgres 数据库并列出可连接、非模板数据库；
- MySQL 执行 SHOW DATABASES，并过滤 information_schema、mysql、performance_schema、sys；
- Snowflake 执行 SHOW DATABASES。

发现失败会返回 HTTP 400 的通用连接失败信息，不将驱动异常或凭据回显给客户端。数据库连通性受网络、数据库监听地址、防火墙、账号授权和 TLS 配置共同影响；本机数据库通常可填 127.0.0.1，但前提是数据库确实监听在该网络接口。

## 3. 提取内容

> 📎 相关代码：`api/loaders/base_loader.py:16-82`、`api/utils.py:42-156`、`api/storage/storage_sync.py:44-51`。

各加载器将元数据归一为 entities 与 relationships：

| 数据 | 当前字段 |
|---|---|
| 表 | description、foreign_keys、columns |
| 列 | type、null、key、description、sample_values |
| 关系 | from、source_column、to、target_column、note |

storage_sync 写入时将列的 null 映射为 Neo4j 的 nullable，将 key 映射为 key_type。表的 foreign_keys 被序列化为 JSON 字符串。列描述会附加可安全转换的样例值；样例值只作为生成与检索辅助，不是完整的数据副本。

加载器通过数据库特定 SQL 抽取少量样例值。生产环境应评估样例值是否包含个人或敏感信息；如不允许暴露，应在加载器或源库权限层禁用/脱敏采样。

## 4. 加载和刷新流程

> 📎 相关代码：`api/core/schema_loader.py:27-146`、`api/core/schema_loader.py:175-234`、`api/core/text2sql.py:941-991`。

加载接口依次流出开始连接、识别数据库类型、加载进度以及 final_result 或 error 事件。其媒体类型是 application/json，但主体是由 MESSAGE_DELIMITER 的固定值分隔的多个 JSON 对象；客户端应按分隔符增量解析。

一次加载器工作通常包含：

1. 在工作线程内打开源库连接、读取元数据、采样并关闭连接；
2. 构造目标 graph_id；
3. 调用 write_schema 写入或合并 schema。

手工刷新、DDL 成功后的自动刷新和 SDK 刷新均使用 replace_existing 语义，最后进入 refresh_schema：先准备新载荷，再替换旧 schema 快照。初次连接使用普通写入语义。

## 5. 结果行限制

> 📎 相关代码：`api/loaders/base_loader.py:7-15`、`api/loaders/postgres_loader.py:534-611`、`api/core/text2sql.py:212-255`。

SQL 查询返回 QueryRows，它仍是 list，但携带 truncated 和 row_limit 元数据。各加载器最多物化 QUERY_MAX_ROWS 行；通过额外读取一行判断是否截断。编排器在截断时发送 result_truncated 事件，并将结果状态写入 QueryResult 元数据和查询历史。

## 6. 运行与维护建议

> 📎 相关代码：`api/core/schema_loader.py:175-234`。

- 数据库账号至少应有读取系统目录、目标 schema 元数据和业务表的权限；建议默认只读。
- Snowflake 支持来自 server extra；仅 SDK 的 load_database_sync 明确限制为 PostgreSQL/MySQL。
- schema 连接与执行的超时应同时在应用层和数据库驱动/服务端配置。应用层 wait_for 只能及时返回给用户，无法保证中止底层同步 I/O。
- 刷新只替换 schema，不自动修改业务指标定义；schema 字段变动后应在指标审核页面复核。
