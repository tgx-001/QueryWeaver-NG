# 25 Schema 检索融合重排与条件式 Neighbor 方案

> 状态：已接受的改进方案，待分阶段实施。本文细化 QueryWeaver-NG 的 Schema 检索改造：初始阶段默认采用“表向量 + 列向量父表 + Connector”，Analysis 判断缺少 Schema 时优先执行定向向量重检索，仍无进展或拓扑不完整时最多触发一次受限 Neighbor fallback。

> 相关文档：[04 当前混合检索层](04-retrieval-layer.md)、[05 当前动态重规划](05-replanning-loop.md)、[22 语义层建设](22-semantic-layer-improvement-plan.md)、[24 低延迟与评测优化](24-low-latency-and-evaluation-plan.md)。

## 1. 背景

当前 Schema 检索会把表向量命中、列向量映射的父表、命中表之间的最短路径表和所有一跳外键邻居一起交给 Analysis。它有较高的兜底召回率，但在大 Schema 和多描述查询中容易出现：

- 一跳 Neighbor 数量随种子表度数快速增长；
- 无直接语义关系的邻居进入 Prompt，干扰表、列和 Join 选择；
- 宽表完整注入导致 Schema 字符数和输入 Token 显著增加；
- 初次检索没有立即应用统一表预算；
- 多轮重探索只做旧表优先的顺序合并，关键的新命中可能在末尾被截断；
- 报告缺少 Gold 表召回、候选来源、Connector 利用率和 Neighbor 边际收益，无法判断增加的表是否有价值。

本方案的核心判断是：

1. **语义召回优先**：表向量和列向量父表负责识别问题直接需要的 Anchor；
2. **Connector 是结构依赖**：负责连接已选 Anchor，不作为普通表与 Anchor 机械竞争 Top-N；
3. **Neighbor 是条件式兜底**：仅在 Analysis 已明确缺少 Schema、定向召回无进展或连接不完整时使用；
4. **Top-N 是拓扑预算，不是列表切片**：选择结果必须保留必要桥接表；
5. **表数、列数和字符数同时受限**：只限制表数不能解决宽表噪声和延迟。

## 2. 当前实现与具体缺口

### 2.1 向量召回

当前 `api/graph.py::_vector_recall()`：

- 对表描述和列描述一次性生成 embedding；
- 分别查询 `qw_schema_tables` 和 `qw_schema_columns`；
- 表命中先加入，列命中映射到父表后追加；
- 按首次出现去重，只返回表名列表。

需要修正的边界：

- Chroma 返回的 `distances` 没有进入候选证据；
- 多个描述各自的排名没有保存，无法做规范 RRF；
- 表向量与列向量的贡献无法独立统计；
- 原始问题 fallback 与改写描述召回没有来源标签；
- 仅凭首次出现顺序不能表达同一表被多个描述共同支持的强度。

### 2.2 图扩展

当前图扩展包含：

- `_fetch_sphere()`：所有命中表的一跳外键邻居，只返回去重表名；
- `_fetch_connecting()`：命中表两两之间最多六跳的所有最短路径表，只返回去重表名。

需要修正的边界：

- Neighbor 不保留来源种子、边、方向和支持次数；
- Connector 不保留种子对、路径长度、候选路径数和表在路径中的角色；
- 无法区分“语义目标表”和“仅用于连接的桥接表”；
- 所有最短路径可能引入多条等长路径上的全部表，而不是选择一条最合适路径；
- 六跳路径对在线 Prompt 通常过长，应配置化并默认收紧。

### 2.3 顺序和预算

`find()` 当前先构造：

```text
hit_names + connecting_names + sphere_names
```

但 `_fetch_table_details()` 在 Neo4j 中使用 `ORDER BY t.name`，完整表详情返回后可能丢失前述相关性顺序。初次检索又不会立即调用统一 Schema 预算。

动态重规划中，`merge_table_results()` 保留全部旧表顺序，再追加新表；`apply_schema_budget()` 从列表尾部截断。结果是：Analysis 明确要求后定向召回的关键新表，可能因为出现得晚而先被删除。

因此，新方案不能只在当前表名列表上追加一次排序函数，而应把检索结果改造成带来源、排名、角色和路径证据的候选模型。

## 3. 目标和非目标

### 3.1 目标

1. 初始检索默认不注入 Neighbor，降低噪声、Schema Token 和 Analysis 延迟；
2. 保留表向量、列向量父表和 Connector 三类有效证据；
3. Analysis 缺 Schema 时继续使用当前表/列描述进行定向向量重检索；
4. 只有定向召回无进展、仍不连通或再次分析仍缺 Schema 时，触发一次受限 Neighbor fallback；
5. 使用 Weighted RRF 融合语义候选，用拓扑闭包感知预算保留必要 Connector；
6. 对候选来源、分数、预算、fallback 和最终使用情况建立 Trace 与评测；
7. Legacy 和 Pipeline V2 共用同一个 Retriever 内核，关闭开关时完全回退当前实现。

### 3.2 非目标

- 不用图全局 PageRank、节点 Degree 或中心性直接替代问题相关性；
- 不让 Neighbor 递归扩展 Neighbor；
- 不因为图上存在路径就强制所有问题使用 Join；
- 不在 Schema 检索层读取业务表的无界真实数据；
- 不把 Gold SQL 或 Gold 表集合注入在线召回；
- 不在没有 held-out 评测的情况下针对 BIRD 50 手工调阈值。

## 4. 术语和候选角色

| 术语 | 定义 | 是否参与普通 Anchor 排名 |
|---|---|---:|
| Anchor | 问题直接需要的语义目标表 | 是 |
| Direct Hit | 表向量或列向量父表命中的 Anchor 候选 | 是 |
| Connector | 连接两个已选 Anchor 的最短路径内部表 | 否，作为结构依赖固定保留 |
| Neighbor | Anchor 的一跳外键邻居，只有 fallback 时产生 | 是，但低权重 |
| Seed | 允许执行图扩展的高排名 Anchor | — |
| Topology Closure | 连接已选 Anchor 所需 Connector 的集合 | — |

Connector 可以同时被向量直接命中。此时它既是 Anchor 又可能承担连接作用，应保留两类来源证据，不应强制降级为纯 Connector。

## 5. 核心数据模型

建议新增 `api/retrieval/models.py`：

```python
class RetrievalEvidence(BaseModel):
    source: Literal[
        "initial_table_vector",
        "initial_column_vector",
        "raw_question_table_vector",
        "replan_table_vector",
        "replan_column_vector",
        "connector",
        "neighbor_fallback",
    ]
    query_index: int | None = None
    rank: int | None = None
    distance: float | None = None
    normalized_similarity: float | None = None
    seed_table: str | None = None
    seed_pair: tuple[str, str] | None = None
    path_length: int | None = None
    retrieval_round: int = 0


class SchemaCandidate(BaseModel):
    table_name: str
    role: Literal["anchor", "connector", "neighbor"]
    evidence: list[RetrievalEvidence]
    source_ranks: dict[str, int]
    fusion_score: float = 0.0
    required_by_paths: list[str] = Field(default_factory=list)
    newly_discovered: bool = False


class ConnectorPath(BaseModel):
    source_anchor: str
    target_anchor: str
    table_path: list[str]
    edge_count: int
    path_score: float


class RetrievalState(BaseModel):
    candidates: dict[str, SchemaCandidate] = Field(default_factory=dict)
    selected_anchors: list[str] = Field(default_factory=list)
    selected_connectors: list[str] = Field(default_factory=list)
    neighbor_fallback_used: bool = False
    used_description_hashes: set[str] = Field(default_factory=set)
    retrieval_fingerprint: str
    round: int = 0
```

进入 Trace 和报告时只保存表名、来源、排名、计数、路径长度和配置版本；不保存完整用户问题、完整描述文本、连接串或数据库结果。

## 6. 总体流程

```mermaid
flowchart TD
    Q[问题/历史] --> D[描述改写或原问题]
    D --> TV[表向量召回]
    D --> CV[列向量召回并映射父表]
    TV --> G[相似度门控]
    CV --> G
    G --> R[表/列 Weighted RRF]
    R --> A[Anchor 候选]
    A --> C[Connector 路径选择]
    C --> B[拓扑闭包感知预算]
    B --> X[Analysis]
    X -->|可翻译| O[SQL 后续链路]
    X -->|缺少 Schema 描述| S[定向表/列向量重检索]
    S --> C2[新旧 Anchor + Connector]
    C2 --> B2[全局重排与预算]
    B2 --> X2[再次 Analysis]
    S -->|无新表/不连通| N[一次 Neighbor fallback]
    X2 -->|仍缺 Schema 且未 fallback| N
    N --> C3[全局重排 + Connector]
    C3 --> B3[最终拓扑预算]
    B3 --> X3[最后一次 Analysis]
    X3 -->|仍不可翻译| F[Follow-up]
```

## 7. 初始召回：三路默认方案

### 7.1 扩大召回，再门控

最终表预算为 `N` 时，Chroma 原始候选数不能直接等于 `N`。建议每个描述先召回较宽候选，例如 `2N～3N` 或独立 `SCHEMA_VECTOR_CANDIDATE_K`，再执行阈值、融合和拓扑预算。

每个描述生成两个排名列表：

- `L_table_i`：表描述向量结果；
- `L_column_i`：列描述向量命中映射后的父表结果。

同一父表被多个列命中时保留多条 evidence，但在单个列表中按最好列排名或配置化聚合，不能重复占据多个最终位置。

### 7.2 相似度门控

固定阈值跨 Embedding 模型、距离度量、表/列集合和数据库不稳定，因此采用三重约束：

1. **最低保留数**：无论阈值如何，至少保留 `min_seeds` 个最高候选；
2. **绝对阈值**：其余候选达到表或列集合独立阈值；
3. **相对差距**：其余候选不能比第一名低超过配置 margin；
4. **最高保留数**：最多保留 `max_seeds` 个语义种子。

示意：

```python
def keep(candidate, *, rank, best_similarity, config):
    if rank <= config.min_seeds:
        return True
    return (
        candidate.similarity >= config.absolute_threshold
        and candidate.similarity >= best_similarity - config.relative_margin
        and rank <= config.max_seeds
    )
```

Chroma 返回值是 distance 还是 similarity 必须由 SchemaIndexAdapter 明确。只有已知 cosine distance 时才能安全换算；其他 metric 应由适配器输出统一的 `normalized_similarity`。如果暂时无法可靠归一化，第一阶段只使用 rank、最小/最大种子数和相对 distance gap，不启用绝对阈值。

表集合和列集合必须独立校准阈值，不能假设两者分布一致。

### 7.3 表/列 Weighted RRF

RRF 不混合原始 distance，只使用各证据列表的排名：

\[
RRF(t)=\sum_l \frac{w_l}{K+rank_l(t)}
\]

建议第一版：

| 来源 | 权重 |
|---|---:|
| 初始表向量 | 1.0 |
| 初始列向量父表 | 0.9 |
| 原始问题 fallback 表向量 | 0.8 |

短列表使用 `K=60` 会显著压平名次差异，建议从 `K=10`、`20`、`60` 做消融后确定。权重和 K 必须进入报告配置。

RRF 输出的是 Anchor 排名，不包含普通 Neighbor。Connector 在 Anchor 确定后计算。

## 8. Connector：拓扑闭包而非普通候选

### 8.1 路径证据

Neo4j 查询需要从只返回表名改为返回：

```text
source_anchor
target_anchor
table_path
edge_count
```

若一对 Anchor 有多条等长路径，不应把所有路径的表全部加入。每条路径按以下证据排序：

- 两端 Anchor 的融合分数；
- 路径长度；
- 是否全部由明确主外键关系组成；
- 路径内部表是否也被语义召回支持；
- 是否引入高连接度、低语义支持的枢纽表。

示意：

\[
pathScore(p)=
\frac{\sqrt{anchorScore(a)\times anchorScore(b)}}{edgeCount(p)}
\times edgeConfidence(p)
\]

优先选择分数最高的一条路径。路径长度上限建议从当前 6 收紧到 3，并保留配置与评测依据；超过上限不应自动构造长 Join，只记录 `connector_path_unavailable`。

### 8.2 不强制所有 Anchor 连通

以下问题可能合法使用独立标量子查询、UNION 或互不连接的结果，因此不能强制所有 Anchor 构成单一连通图。Topology Closure 只在以下情况下应用：

- 图中存在明确关系路径；
- 问题或 SemanticIntent 表示实体需要关联；
- Analysis 需要通过 Join 访问这些表。

没有路径时保留 Anchor 并记录 warning，不能虚构 Join。

## 9. Top-N：拓扑闭包感知预算

禁止对 `Anchor + Connector` 混合列表执行普通 `[:N]`。正确含义是：

> 在总表数预算 N 内，选择语义收益最高、且保留必要 Connector 的候选子图。

建议贪心实现：

```python
selected_anchors = [anchor_ranking[0]]
selected_connectors = set()

for candidate in anchor_ranking[1:]:
    trial_anchors = selected_anchors + [candidate]
    trial_paths = choose_connector_paths(trial_anchors)
    trial_connectors = connector_closure(trial_paths)
    trial_tables = set(trial_anchors) | trial_connectors

    if len(trial_tables) <= max_tables:
        selected_anchors = trial_anchors
        selected_connectors = trial_connectors
```

可使用边际收益/成本作为候选顺序的二次排序：

\[
priority(t)=\frac{RRF(t)}{1+newConnectorCount(t)}
\]

但最高排名的 1～2 个 Anchor 应先保底，防止复杂但核心的表因连接成本较高被删除。

如果必要 Connector 导致超预算，应按顺序：

1. 删除边际收益最低的非保底 Anchor；
2. 重新计算拓扑闭包；
3. 仍无法满足时返回 `schema_budget_insufficient`；
4. 不允许静默删除 Connector 后输出断裂 Schema。

Connector 一旦被选中路径依赖，就固定保留，不参与普通淘汰。

## 10. Analysis 定向重探索

### 10.1 保留当前主路径

Analysis 返回：

- `table_descriptions`：缺失表的通用 Schema 描述；
- `column_descriptions`：缺失列的通用 Schema 描述；
- `is_sql_translatable=false`。

当前 `normalize_descriptions()` 会进行拆分、去空和跨轮去重；该能力继续保留。传入 descriptions 后，检索层跳过描述改写 LLM，只做 embedding、向量召回和图查询，因此不会额外增加一个生成模型调用。

### 10.2 本轮定向证据优先

定向重检索新增列表：

- `L_replan_table_i`；
- `L_replan_column_i`。

建议权重：

| 来源 | 初始建议权重 |
|---|---:|
| 本轮 Analysis 表描述向量 | 1.2 |
| 本轮 Analysis 列描述父表 | 1.1 |
| 初始表向量 | 1.0 |
| 初始列向量父表 | 0.9 |
| 原始问题 fallback | 0.8 |
| Neighbor fallback | 0.3～0.4 |

每轮获得新候选后，对旧、新候选统一重算融合分数，不能继续采用“旧表全部在前，新表全部追加”的截断方式。

### 10.3 重探索顺序

```text
Analysis 缺 Schema
  → 归一化并去重缺失描述
  → 表/列定向向量召回
  → 如有新 Anchor：与当前 Anchor 重新融合
  → 计算新旧 Anchor 的 Connector
  → 拓扑预算选择
  → Schema 指纹变化后再次 Analysis
```

若定向召回没有新增表、只返回已有表或融合后的 Schema 指纹未变化，不应直接重复 Analysis，应进入一次性 Neighbor 判断或停止。

## 11. 条件式 Neighbor fallback

### 11.1 触发条件

满足任一条件且本请求尚未使用 Neighbor：

1. Analysis 给出缺失描述，但定向向量召回没有新 Anchor；
2. 新 Anchor 与当前核心 Anchor 之间无法形成所需连接；
3. 定向召回和 Connector 后再次 Analysis，仍报告 Schema 缺失；
4. 只有一个高置信 Anchor，Connector 无法工作；
5. 所有非保底向量候选都未通过阈值。

若 Analysis 缺失原因是业务口径、用户身份、时间范围或过滤值，而不是表列缺失，`normalize_descriptions()` 应返回空，不触发 Neighbor。

### 11.2 种子选择

Neighbor 种子按以下顺序选择：

1. 本轮定向向量命中的高排名新 Anchor；
2. 初始 RRF 高排名 Anchor；
3. Analysis 明确列入 `tables_used` 且确实存在于候选 Schema 的表。

禁止使用以下节点作为下一次扩展种子：

- 纯 Connector；
- 上一轮 Neighbor；
- 低于阈值且未保底的候选；
- 无来源证据的表。

这保证 Neighbor 只扩展一跳，不形成广度搜索爆炸。

### 11.3 Neighbor 排名

Neighbor 不需要伪造文本相似度。使用种子传播证据形成内部排名：

\[
neighborScore(t)=
\sum_{s\rightarrow t}
\frac{1}{K_s+rank(s)}
\times edgeConfidence(s,t)
\times hubPenalty(t)
\]

其中：

\[
hubPenalty(t)=\frac{1}{\log(2+degree(t))}
\]

当前全部边都是已加载外键时，`edgeConfidence` 第一版可统一为 1。被多个高排名种子共同连接的 Neighbor 排名更高；高 Degree 枢纽表受到轻微惩罚。

Neighbor 作为低权重 Anchor 候选加入全局融合，随后重新计算 Connector 和拓扑预算。纯粹因为邻接产生的表不能直接固定进入 Prompt。

### 11.4 次数和预算

建议初始限制：

```text
每个请求 Neighbor fallback：最多 1 次
Neighbor Seed：最多 4 个
扩展深度：1 跳
新增 Neighbor 候选：最多 3 个
Neighbor 不得继续扩展 Neighbor
```

若最后一次 Analysis 仍不可翻译，返回精确 Follow-up；不能再次扩大图搜索。

## 12. 列级和字符预算

最终表集合还需应用列级预算：

### 12.1 Anchor 表

优先保留：

- 表/列向量命中的列；
- 主键、外键；
- Evidence/指标/用户规则引用的列；
- Analysis 缺失描述命中的列；
- Join、过滤、投影和聚合候选列。

小表可以保留全列；宽表按列排名和字符预算裁剪。

### 12.2 Connector 表

默认只注入：

- 主键；
- 路径使用的外键；
- 同时被语义召回命中的列；
- 必要的表说明和关系摘要。

纯 Connector 不需要完整业务列。

### 12.3 三重硬预算

```text
max_tables
max_columns_total
max_schema_chars
```

应用顺序为：拓扑表预算 → 列优先级裁剪 → 字符预算。任何裁剪都应返回被裁剪数量和原因；不得截断到半个 JSON/Schema 项。

## 13. 服务接口与兼容

建议把当前单体 `find()` 拆为内部 Retriever 服务，保留 `find()` 作为兼容适配器：

```python
class SchemaRetriever:
    async def retrieve_initial(
        self, request: InitialRetrievalRequest
    ) -> RankedSchemaResult: ...

    async def retrieve_supplementary(
        self, request: SupplementaryRetrievalRequest
    ) -> RankedSchemaResult: ...

    async def expand_neighbors_once(
        self, request: NeighborFallbackRequest
    ) -> RankedSchemaResult: ...
```

建议目录：

```text
api/retrieval/
├── models.py
├── vector.py
├── fusion.py
├── graph_paths.py
├── budget.py
├── service.py
└── trace.py
```

职责：

| 模块 | 责任 |
|---|---|
| `vector.py` | embedding、表/列列表、distance/rank 证据 |
| `fusion.py` | 门控、Weighted RRF、来源权重 |
| `graph_paths.py` | Connector 路径和一次 Neighbor |
| `budget.py` | Anchor 选择、拓扑闭包、列/字符预算 |
| `service.py` | 初始、定向、fallback 状态机 |
| `trace.py` | 安全摘要和指标 |

Legacy `run_query()` 和 Pipeline V2 的 `SchemaMetricRetrievalStage`、`AnalysisAndReplanStage` 都应注入同一 `SchemaRetriever`，避免两条链路产生不同召回行为。

兼容输出仍可由适配器转换为：

```text
[table_name, description, foreign_keys_text, columns]
```

但 Pipeline State 和评测报告应保留完整排名证据。

## 14. 配置草案

所有新行为默认关闭：

```dotenv
SCHEMA_RETRIEVAL_V2_ENABLED=false

# 向量候选与门控
SCHEMA_VECTOR_CANDIDATE_K=30
SCHEMA_VECTOR_MIN_SEEDS=2
SCHEMA_VECTOR_MAX_SEEDS=6
SCHEMA_TABLE_MIN_SIMILARITY=
SCHEMA_COLUMN_MIN_SIMILARITY=
SCHEMA_VECTOR_RELATIVE_MARGIN=

# RRF
SCHEMA_RRF_K=10
SCHEMA_TABLE_VECTOR_WEIGHT=1.0
SCHEMA_COLUMN_VECTOR_WEIGHT=0.9
SCHEMA_RAW_QUERY_WEIGHT=0.8
SCHEMA_REPLAN_TABLE_WEIGHT=1.2
SCHEMA_REPLAN_COLUMN_WEIGHT=1.1
SCHEMA_NEIGHBOR_WEIGHT=0.35

# Connector 与拓扑
SCHEMA_CONNECTOR_MAX_HOPS=3
SCHEMA_MIN_ANCHORS=2
SCHEMA_MAX_ANCHORS=6
SCHEMA_MAX_TABLES=10
SCHEMA_MAX_CONNECTORS=4
SCHEMA_TOPOLOGY_CLOSURE_ENABLED=true

# 条件式 Neighbor
SCHEMA_NEIGHBOR_FALLBACK_ENABLED=true
SCHEMA_NEIGHBOR_MAX_USES=1
SCHEMA_NEIGHBOR_MAX_SEEDS=4
SCHEMA_NEIGHBOR_MAX_TABLES=3

# Prompt 预算
SCHEMA_MAX_COLUMNS_TOTAL=120
SCHEMA_MAX_CONTEXT_CHARS=14000
```

空相似度阈值表示禁用绝对阈值，仅使用排名、相对差距和 min/max seeds。配置加载时必须校验范围，并在报告中记录实际解析值。

## 15. Pipeline V2 状态机

建议在现有 `AnalysisAndReplanStage` 中显式维护：

```python
class SchemaReplanState(BaseModel):
    analysis_calls: int = 0
    direct_retrieval_rounds: int = 0
    neighbor_fallback_used: bool = False
    used_description_hashes: set[str] = Field(default_factory=set)
    schema_fingerprints: list[str] = Field(default_factory=list)
    new_anchor_tables: list[str] = Field(default_factory=list)
    connector_tables: list[str] = Field(default_factory=list)
    neighbor_tables: list[str] = Field(default_factory=list)
```

建议流程：

```python
analysis = analyze(schema)

if analysis.is_sql_translatable:
    return analysis

descriptions = normalize_descriptions(analysis)
if not descriptions:
    return followup(analysis)

direct = retrieve_supplementary(descriptions, retrieval_state)

if direct.has_schema_progress:
    schema = select_with_topology_budget(direct)
    analysis = analyze(schema)
    if analysis.is_sql_translatable:
        return analysis

if should_use_neighbor_fallback(analysis, direct, retrieval_state):
    fallback = expand_neighbors_once(retrieval_state)
    schema = select_with_topology_budget(fallback)
    if schema.fingerprint_changed:
        analysis = analyze(schema)

return analysis if analysis.is_sql_translatable else followup(analysis)
```

`has_schema_progress` 必须同时考虑：

- 是否有新 Anchor；
- 是否补齐新的 Connector；
- 最终进入 Prompt 的 Schema 指纹是否变化。

仅召回候选但全部被预算淘汰，不算进展，不应重复调用 Analysis。

## 16. 停止条件

任一条件满足即停止本轮或整个重探索：

- Analysis 成功生成非空 SQL；
- 缺失原因与 Schema 无关；
- 表/列描述为空或全部已使用；
- 定向召回无新候选且 Neighbor 已使用；
- 选中 Schema 指纹未变化；
- 新候选全部被阈值或预算淘汰；
- 达到 Analysis 调用、向量检索、Neighbor 或总 deadline 预算；
- 检索发生不可重试错误；
- 无法在拓扑预算内保留必要路径。

建议默认最多三次 Analysis：初始一次、定向召回后一次、Neighbor fallback 后一次。简单题仍只有一次 Analysis。

## 17. Trace 与报告

新增安全摘要：

```json
{
  "stage": "schema_retrieval",
  "retrieval_version": "schema-retrieval-v2",
  "round": 1,
  "candidate_counts": {
    "table_vector": 8,
    "column_parent": 6,
    "connector": 2,
    "neighbor": 0
  },
  "selected_counts": {
    "anchor": 5,
    "connector": 2
  },
  "neighbor_fallback_used": false,
  "schema_chars": 9320,
  "schema_fingerprint_changed": true,
  "truncated": true
}
```

评测逐题建议保存：

- initial/replan Gold table recall；
- Anchor、Connector、Neighbor 表名和来源；
- 候选数、选中数、列数和字符数；
- RRF K、权重、阈值和预算；
- Neighbor 是否触发、新增表是否被最终 SQL 使用；
- Connector 是否被最终 SQL Join 使用；
- 检索、Analysis 和整体耗时；
- schema replan 轮次、Analysis 调用次数和停止原因。

默认日志不记录完整问题、完整缺失描述、完整 Schema 或完整 Prompt。

## 18. Evaluation 设计

### 18.1 Gold Schema 指标

从 Gold SQL AST 提取表集合，新增：

| 指标 | 含义 |
|---|---|
| `gold_table_recall` | Gold 表中有多少进入最终 Schema |
| `complete_gold_table_recall` | 是否召回全部 Gold 表 |
| `gold_anchor_recall` | Gold 语义目标表召回率 |
| `gold_connector_recall` | Gold Join 必要桥接表召回率 |
| `schema_precision_proxy` | 最终 SQL 使用表数 / 注入表数 |
| `neighbor_marginal_utility` | Neighbor 新增表最终被 SQL 使用的比例 |
| `connector_utility` | Connector 最终被 SQL 使用的比例 |

Gold 指标只用于离线评测，不参与在线排序。

### 18.2 资源指标

- 平均/P50/P95 注入表数；
- 平均/P50/P95 注入列数；
- Schema 字符数和 Token；
- 向量、Connector、Neighbor 查询耗时；
- Analysis P50/P95；
- 每题 Analysis 调用数；
- 最终 Text2SQL 执行准确率。

### 18.3 消融矩阵

| 组 | 召回方案 |
|---|---|
| A | 当前 Vector + Connector + 无条件 Neighbor |
| B | 阈值/门控 + 表/列向量 + Connector，无 Neighbor |
| C | B + 条件式 Neighbor fallback |
| D | C + 列/字符预算 |

保持模型、Prompt、数据库快照、数据集、并发和随机种子一致。阈值和权重在独立 calibration 分区选择，冻结后再运行 held-out；不得在同一 50 题上反复调参后把结果作为泛化结论。

## 19. 测试矩阵

### 19.1 单元测试

- Chroma 多查询列表的 rank/distance/evidence 保留；
- 表和列集合独立门控；
- min/max seeds、相对 gap 和空绝对阈值；
- 多列表 Weighted RRF、缺失列表和稳定 tie-break；
- Connector 路径评分、等长路径选择和最大跳数；
- Connector 固定保留，普通 Top-N 不能删除必要桥接表；
- 边际收益/新增 Connector 成本；
- Neighbor 种子过滤、一次性限制、Hub 惩罚；
- Schema 指纹、描述 hash 和停止条件；
- 列级/字符预算不产生半结构输出。

### 19.2 集成测试

- 初始召回默认不调用 `_fetch_sphere()`；
- 多 Anchor 正确补齐 Connector；
- Analysis 描述触发定向路径且跳过描述改写 LLM；
- 定向召回无进展时只触发一次 Neighbor；
- 定向召回成功后不无条件触发 Neighbor；
- Neighbor 找到表后重新计算 Connector 和预算；
- 纯 Connector 不成为下一轮 Neighbor Seed；
- Legacy/V2 在同一 fixture 上返回等价 Schema；
- V2 取消时 Chroma/Neo4j 任务和 capability 正确释放；
- 关闭开关后保持现有行为。

### 19.3 回归场景

- 单表问题不引入邻居；
- 两表直接外键无需 Connector；
- 多对多关系保留 Junction Connector；
- 单高置信种子、缺少相关表时 Neighbor 能补回；
- 宽表只注入命中列、PK/FK；
- 两个合法独立标量子查询不被强制错误连接；
- 必要路径超预算时明确失败而非输出断裂 Schema；
- 本轮关键新表不会因为旧表优先而被截断。

## 20. 分阶段实施

### P0-A：保存证据，不改变行为

1. 为向量结果保存 query、rank、distance 和来源；
2. 修复 `_fetch_table_details()` 导致的输入排序丢失；
3. 为 Connector/Neighbor 查询返回结构证据；
4. 增加 Trace 和离线 Gold Schema 指标；
5. 保持当前候选选择行为，建立基线。

### P0-B：初始三路召回

1. 实现表/列门控和 Weighted RRF；
2. 默认初始召回关闭 Neighbor；
3. Connector 改为路径闭包；
4. 初始阶段立即应用表、列、字符预算；
5. feature flag 下运行 A/B。

### P0-C：定向重检索与条件式 Neighbor

1. 将 Analysis 描述接入新的 supplementary 接口；
2. 全量旧/新候选重新融合，不再追加截断；
3. 实现一次性 Neighbor 状态和触发条件；
4. 增加 Schema 指纹停止条件；
5. 比较 B/C/D 组并人工复核召回回退。

### P1：调参与默认切换

1. 在 calibration 数据集选择阈值、K、权重和预算；
2. 在 held-out 和多模型上验证；
3. 在受控生产流量 observe；
4. 达到质量门槛后将 V2 设为默认；
5. 保留旧 Retriever 开关至少一个发布周期。

## 21. 建议验收门槛

| 指标 | 建议门槛 |
|---|---:|
| `complete_gold_table_recall` | 不低于当前方案；hard 单独观察 |
| Text2SQL 执行准确率 | 不低于相同模型/Prompt 基线 |
| 已通过用例回退 | 默认 0，任何回退逐题复核 |
| 平均注入表数 | 相对当前降低 ≥ 30% |
| Schema 平均字符数 | 相对当前降低 ≥ 20% |
| Analysis 输入 Token | 相对当前降低且记录 Provider 可用数据 |
| Analysis P50 | 相对当前降低 ≥ 10%，或给出模型侧解释 |
| 必要 Connector 被预算删除 | 0 |
| Neighbor fallback 次数 | 每题 ≤ 1 |
| Neighbor 边际使用率 | 持续报告；过低则收紧触发条件 |
| 敏感信息进入 Trace/报告 | 0 |

表数和延迟目标不能以牺牲 complete Gold table recall 和执行准确率为代价。

## 22. 风险与控制

| 风险 | 控制 |
|---|---|
| 阈值过严导致 Anchor 漏召回 | min seeds、相对 gap、条件式 Neighbor、定向重检索 |
| RRF 权重过拟合一个模型 | calibration/held-out、多模型验证、配置化 |
| Connector 路径过长引入噪声 | 默认三跳、路径评分、只选一条路径 |
| Top-N 删除桥接表 | Connector 固定保留、拓扑闭包预算 |
| Neighbor fallback 再次膨胀 | 一次、一跳、少量 Seed、少量新增表 |
| 新定向表被旧表挤出 | 所有候选统一重排，取消旧表顺序特权 |
| 列裁剪删除必要字段 | PK/FK、命中列、规则/指标引用列保底 |
| 图不存在关系但查询可以独立子查询 | 不强制全图连通，保留 warning |
| Retriever V2 与 Legacy 分叉 | 单一服务内核、兼容适配器、golden contract |

## 23. 回滚

- 关闭 `SCHEMA_RETRIEVAL_V2_ENABLED`，恢复当前 `find()`；
- 单独关闭相似度阈值，仅保留 rank 和 min/max seeds；
- 单独关闭 RRF，保留证据采集；
- 单独关闭 Neighbor fallback；
- 恢复当前 `MAX_SCHEMA_TABLES` 预算和完整列输出；
- 报告新增字段保持可选，旧 JSON 继续读取。

回滚不得删除已记录的 retrieval version、候选计数、阈值、权重和 Schema 指纹。

## 24. 完成定义

- 初始召回默认只使用表向量、列向量父表和 Connector；
- 向量 rank/distance、候选来源和 Connector 路径可追踪；
- Analysis 表/列描述继续驱动定向重检索；
- 定向召回无进展或仍缺 Schema 时，Neighbor 最多触发一次；
- Connector 作为拓扑依赖固定保留，不被普通 Top-N 删除；
- 初始和重探索都使用统一的拓扑、表、列和字符预算；
- 旧、新候选每轮统一重排，关键新表不会因追加顺序被裁掉；
- 报告能比较 Gold Schema recall、噪声、Token、延迟和最终准确率；
- Legacy 和 Pipeline V2 共用 Retriever 内核；
- 功能开关、测试、灰度和回滚路径完整。
