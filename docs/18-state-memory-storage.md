# 18 会话、Schema、记忆与结果存储演进

> 状态：设计提案 + P1 capability/Schema reliability 已实现。`api/capabilities`、不可变 PipelineState、Schema Job coordinator/storage adapter 已落地；会话、Artifact、长期记忆和 RLS 仍未完成。当前实施记录见 [21](21-p1-pipeline-capabilities-schema-reliability.md)。

## 1. 状态边界

QueryWeaver-NG 当前有多种“记忆/历史”，职责必须明确：

| 状态 | 当前/目标职责 | 权威性 |
|---|---|---|
| 客户端短历史 | 当前请求上下文，最多 `SHORT_MEMORY_LENGTH` | 非权威，由客户端传入 |
| ConversationStore | 目标：完整消息和阶段 Trace，可恢复会话 | 会话权威源 |
| Chroma query memory | 相似问题与 SQL 案例 | 检索索引，不是会话源 |
| Graphiti | 用户/数据库长期事实与摘要 | 语义记忆，不是审计源 |
| QueryHistory | 成功查询元数据、预览和结果 Artifact | 用户产品历史 |
| Audit | 安全与管理操作证据 | 审计权威源 |
| Evaluation artifacts | 离线数据集执行和比较结果 | 质量证据 |

这些状态可以相互引用 ID，但不能互相替代。

## 2. Schema Governance

> 相关代码：`api/core/text2sql.py:460-520`、`api/graph.py:365-422`、`api/config.py:384-417`。

现有重探索已经有轮次、描述去重、无新增表退出和表预算。建议把它们显式建模：

```python
@dataclass(slots=True)
class SchemaGovernanceState:
    request_id: str
    calls: int = 0
    successes: int = 0
    failures: int = 0
    empty_results: int = 0
    consecutive_no_new_tables: int = 0
    consecutive_same_query: int = 0
    seen_tables: set[str] = field(default_factory=set)
    used_description_signatures: set[str] = field(default_factory=set)
    locked: bool = False
    lock_reason: str | None = None
    budget_truncated: bool = False
```

建议 lock reason：

- `translatable`：Analysis 已可翻译；
- `no_missing_descriptions`：失败与 Schema 无关；
- `no_new_tables`：补充检索没有进展；
- `table_budget`：达到 MAX_SCHEMA_TABLES；
- `round_budget`：达到 SCHEMA_REEXPLORATION_ROUNDS；
- `repeated_query`：重复相同补充描述；
- `retrieval_failures`：连续检索失败。

这些原因进入 Trace 和评测报告。第一阶段只做请求内状态；服务端 ConversationStore 稳定后，再决定是否跨轮复用 seen tables 和 lock 摘要。

## 3. Schema 同步可靠性

> 相关代码：`api/storage/storage_sync.py:203-321`、`api/loaders/postgres_loader.py`、`mysql_loader.py`、`snowflake_loader.py`。

现有 `prepare_schema()` 会在删除旧快照前完成 LLM 描述和 embedding，必须保留。建议补充：

### 3.1 Job 模型

```python
class SchemaSyncJob(BaseModel):
    job_id: str
    graph_id: str
    mode: Literal["initial", "refresh", "ddl_refresh"]
    status: Literal["pending", "extracting", "preparing", "committing", "completed", "failed"]
    started_at: datetime
    updated_at: datetime
    total_tables: int | None = None
    processed_tables: int = 0
    retry_count: int = 0
    error_code: str | None = None
    resumable: bool = False
```

### 3.2 失败分类

- transient：模型限流、embedding 超时、Neo4j/Chroma 临时不可用；
- source_auth：源库认证或权限；
- source_schema：不支持的类型、对象消失；
- invalid_config：URL、模型或存储配置；
- permanent_data：序列化或约束错误；
- partial_commit：Neo4j 与 Chroma 提交状态不一致。

只对 transient 做带抖动的指数退避。连续相同永久错误达到阈值立即停止，不要逐表重复失败。

### 3.3 一致性

- prepare 阶段不得删除旧快照；
- commit 记录 snapshot/version ID；
- Chroma metadata 和 Neo4j Database 节点记录相同版本；
- 查询默认只读取 active version；
- 完整新版本就绪后再切换 active，随后异步清理旧版本；
- 若第一阶段暂不引入版本化，至少记录 commit phase，并提供一致性检查与重建命令。

版本化切换比“删除后重写”更稳健，但属于较大变更，应在评测和 Stage 重构之后实施。

### 3.4 续跑

SchemaExtractor 输出稳定 table key；Job 记录已完成表和失败摘要。续跑只跳过同一源结构哈希下已成功的表。源结构变化后不得盲目复用旧进度。

## 4. ConversationStore

### 4.1 目标

- 服务端按用户保存完整对话；
- 支持断线恢复、分页、删除和短窗口加载；
- 保存用户消息、Assistant 最终回复、工具/阶段摘要和 request_id；
- 为评测和调试提供稳定 Trace 来源；
- 不把 Graphiti 当作逐消息日志。

### 4.2 接口

```python
class ConversationStore(Protocol):
    async def create(self, user_id: str, conversation_id: str) -> Conversation: ...
    async def get(self, user_id: str, conversation_id: str) -> Conversation | None: ...
    async def append(self, user_id: str, conversation_id: str, messages: Sequence[Message]) -> None: ...
    async def get_recent(self, user_id: str, conversation_id: str, limit: int) -> list[Message]: ...
    async def list(self, user_id: str, limit: int, cursor: str | None) -> ConversationPage: ...
    async def delete(self, user_id: str, conversation_id: str) -> bool: ...
```

每次读写都必须显式包含 user_id。管理员跨用户访问需要独立接口和审计。

### 4.3 请求兼容

`QueryRequest` 增加可选 `conversation_id`：

- 未提供：继续使用客户端 chat/result 历史；
- 提供且开关开启：服务端加载最近历史，并把本轮消息和结果追加；
- 同时提供历史和 conversation_id 时，默认以服务端为准，或严格校验不冲突；
- `request_id` 用于幂等，重复提交不得重复执行写操作或重复追加消息。

## 5. Verified Query Memory

> 相关代码：`api/memory/memory_tool.py:135-167`、`api/memory/memory_tool.py:306-333`、`api/memory/scope.py:10-23`。

当前查询记忆保存 `success`，检索时同时返回成功与失败案例。建议扩展 metadata：

```text
verification_status: auto_success | user_verified | admin_verified | rejected
quality_score: 0.0 - 1.0
feedback_count: int
last_verified_at: epoch
source_request_id: str
schema_version: str | null
```

### 5.1 晋级规则

- SQL 执行成功只能标记 `auto_success`；
- 用户明确点赞/确认结果才标记 `user_verified`；
- 管理员或评测数据集确认可标记 `admin_verified`；
- 用户纠错、策略违规或结果错误标记 `rejected`；
- Schema 版本变化后降低分数或要求重新验证。

### 5.2 召回排序

优先级建议：管理员验证 > 用户验证 > 自动成功；rejected 默认不作为正向 few-shot。相似度只是一个因子，还需结合验证等级、Schema 版本和新鲜度。

失败案例可以单独用于“避免重复错误”，不能与正确案例混在同一 Prompt 区块。

## 6. ResultArtifactStore

> 相关代码：`api/history/service.py:24-102`、`api/config.py:417-421`。

本地 CSV 在单实例中简单有效，但多实例或临时容器环境需要抽象：

```python
class ResultArtifactStore(Protocol):
    async def put_rows(self, owner_id: str, artifact_id: str, rows: Iterable[Mapping]) -> ArtifactMetadata: ...
    async def open(self, owner_id: str, artifact_id: str) -> AsyncIterator[bytes]: ...
    async def delete(self, owner_id: str, artifact_id: str) -> bool: ...
    async def exists(self, owner_id: str, artifact_id: str) -> bool: ...
```

### 6.1 本地实现

- 延续 user_id 哈希目录；
- 路径由 store 内部生成，调用方不能传绝对路径；
- 保留 CSV 公式注入防护；
- 临时文件写完后原子替换；
- 下载仍校验 Neo4j 历史所有权。

### 6.2 对象存储实现

- object key 不含邮箱和原始 graph 名；
- 服务端代理下载或生成短期签名 URL；
- metadata 保存大小、行数、内容类型、校验和和过期时间；
- 上传失败不能留下指向不存在对象的历史记录；
- 删除历史时按策略同步删除 Artifact，并写 Audit。

## 7. 可选业务 RLS

graph_id 作用域隔离的是 QueryWeaver 的 Schema、指标和记忆，不会自动限制共享源数据库中的业务行。如果企业场景需要按部门、区域或用户过滤：

1. 首选数据库原生 RLS、只读角色、视图或安全存储过程；
2. QueryWeaver 使用用户到数据库角色/连接的安全映射；
3. 应用策略层可以验证必须存在的租户谓词；
4. 必须改写 SQL 时使用 sqlglot AST 和参数绑定；
5. 禁止通过正则在 SQL 字符串尾部拼接 WHERE；
6. RLS 规则版本、决策和拒绝必须审计；
7. RLS 测试必须覆盖子查询、CTE、别名、UNION、聚合、窗口和不可解析 SQL。

RLS 不属于首批交付，除非存在明确的共享数据源授权需求。

## 8. 数据生命周期

| 数据 | 创建 | 更新 | 删除 |
|---|---|---|---|
| Conversation | 首次 conversation_id | 每轮追加 | 用户删除/保留策略 |
| Query memory | SQL 结束 | 反馈和验证 | graph 删除、用户删除、过期 |
| Graphiti | 对话摘要 | 长期事实更新 | graph 删除、用户删除 |
| Query history | 成功查询 | 通常不可变 | 用户删除/保留策略 |
| Result artifact | 历史保存 | 不覆盖 | 与历史一致或过期清理 |
| Audit | 安全操作 | 不可变追加 | 合规保留策略 |
| Evaluation | 离线运行 | 新版本产物 | 质量产物保留策略 |

graph 删除必须继续清理 Neo4j、四个 Chroma collection、Graphiti group，并扩展到 Conversation 引用、Artifact 和验证记忆。

## 9. 测试与验收

- Schema Governance 对重复、空结果、无新增、预算和失败产生稳定 lock reason；
- prepare 失败时旧 Schema 可用；commit 故障可检测并恢复；
- ConversationStore 所有接口强制用户作用域，重复 request_id 幂等；
- verified memory 排序和过滤符合等级，rejected 不进入正向上下文；
- 本地与对象 ResultArtifactStore 通过相同契约测试；
- 历史元数据与 Artifact 不出现悬挂引用；
- graph/用户删除覆盖所有相关状态；
- RLS 如启用，数据库原生策略和应用验证均有跨租户负面测试。
