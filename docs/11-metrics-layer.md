# 11 业务指标知识层

> 相关代码：api/metrics、api/routes/metrics.py、api/core/text2sql.py、api/storage。

## 1. 作用与开关

> 📎 相关代码：`api/metrics/retriever.py:24-98`、`api/core/text2sql.py:385-399`。

业务指标层把指标定义、同义词、口径、公式和字段引用从业务文档中提取出来。导入时使用 LLM，查询时只使用 embedding、Chroma 和 Neo4j，不再调用 LLM 检索指标。

METRICS_ENABLED 的默认值是 false。关闭时，Text2SQL 主链路不创建指标检索任务，也不向 AnalysisAgent 注入指标上下文；指标导入和管理 API 本身不受该开关阻止。启用后，初始 schema 检索与指标检索在相关性通过后并发执行。

## 2. 领域模型

> 📎 相关代码：`api/metrics/models.py:8-40`。

一个 Metric 包含：

- name；
- synonyms；
- description；
- 可选 default_caliber；
- 零个或多个 MetricCaliber。

每个 MetricCaliber 包含 name、definition、formula、sql_template、referenced_columns 和 is_default。模型校验保证最多一个默认口径；若 Metric.default_caliber 非空，必须引用现有口径，并会同步 is_default 标志。

## 3. 文件导入和预览

> 📎 相关代码：`api/routes/metrics.py:85-127`、`api/metrics/import_service.py:44-195`。

### 3.1 支持格式与安全检查

> 📎 相关代码：`api/metrics/document_parser.py:22-141`。

支持扩展名为 md、txt、csv、pdf、docx、xlsx 的业务文档：

| 类型 | 解析方式 |
|---|---|
| md、txt | UTF-8-SIG、UTF-8 或 GB18030 解码 |
| csv | CSV 行转为竖线分隔的文本 |
| pdf | pypdf 提取页面文本 |
| docx | python-docx 提取段落和表格 |
| xlsx | openpyxl 以只读方式提取工作表和单元格 |

文件名会移除路径和控制字符。Office 文件在解析前检查 ZIP 条目数和解压后大小，防止压缩炸弹；原始文件和提取文本分别受 METRIC_IMPORT_MAX_BYTES 与 METRIC_IMPORT_MAX_EXTRACTED_CHARS 限制。

### 3.2 分块与提取

> 📎 相关代码：`api/metrics/extractor.py:21-57`、`api/metrics/extractor.py:89-125`。

chunk_document 优先按 Markdown 标题分割。没有标题时按空行分段；超过 4000 字符的块按固定字符长度切开。当前实现不使用 LangChain 或语义分块器。

每个块调用服务端统一模型配置的 LLM，并期望一个包含 metrics 的 JSON 对象。格式错误或单块模型失败只跳过该块；最终按指标 name 去重，保留首次出现项。HTTP 导入接口不接受本次请求的 custom_model 或 custom_api_key。

### 3.3 审核状态

> 📎 相关代码：`api/metrics/import_service.py:44-121`、`api/metrics/import_service.py:122-195`、`api/routes/metrics.py:85-127`。

上传先创建 MetricImport，状态为 preview，并把提取到的完整指标 JSON 保存在 Neo4j。用户可以读取和修改预览；发布后：

1. write_metrics 将指标写入 Neo4j 和 Chroma；
2. 导入批次更新为 published 并写入 published_at。

空预览不能发布。已发布批次不可编辑或删除，以保留审计；同一发布接口重复调用是幂等的状态读取。

## 4. 正式双存储

> 📎 相关代码：`api/metrics/store.py:70-153`。

### 4.1 Neo4j

> 📎 相关代码：`api/metrics/store.py:70-153`、`api/metrics/store.py:40-69`。

write_metrics 使用 MERGE 写入：

- Metric，保存 description、synonyms、default_caliber、source_import_id；
- MetricCaliber，保存定义、公式、SQL 模板、字段引用与默认标志；
- Metric - HAS_CALIBER - MetricCaliber；
- 对 referenced_columns 中的 table.column 格式引用，尽力创建 MetricCaliber - USES - schema 节点关系。

字段引用无法解析不会阻止指标发布。没有点号的裸表名不会进入 USES 解析。当前 upsert 是合并语义：为已有指标提交较少口径时，不会自动删除旧 MetricCaliber 或旧 USES 关系；需要完全替换时，应先通过指标删除 API 删除旧指标后再写入。

### 4.2 Chroma

> 📎 相关代码：`api/metrics/store.py:20-39`。

每个指标在 qw_metrics 中有一个向量。document 由指标名、同义词、说明，以及每个口径的名称、定义和公式拼接；metadata 包含 graph_id、metric_name、口径名称、默认口径和 source_import_id。embedding 失败时该指标仍会写入 Neo4j，但不会获得向量召回能力。

## 5. 查询检索和提示注入

> 📎 相关代码：`api/metrics/retriever.py:17-98`、`api/metrics/retriever.py:99-136`、`api/core/text2sql.py:394-399`。

find_metrics：

1. 对用户问题生成一个 embedding；
2. 在 qw_metrics 中按 graph_id 和 METRIC_TOP_K 查询；
3. 从 Neo4j 读回命中 Metric 及其所有 MetricCaliber；
4. 生成 metric_context 文本。

embedding、向量或图读取任一步失败都会返回空列表，主 Text2SQL 查询继续。metric_context 告知 AnalysisAgent：指标定义是权威业务知识；若问题未指定口径且存在默认口径，使用默认口径；没有默认口径且多个口径存在时不得猜测，必须将 SQL 标记为不可翻译并发起追问。

指标上下文不能覆盖 schema 正确性。公式中每个实际使用的表和字段仍必须出现在当前候选 schema 中。

## 6. API 与权限

> 📎 相关代码：`api/routes/metrics.py:66-83`、`api/routes/metrics.py:237-243`。

指标路由只允许当前用户的私有、存在数据库；公共演示图返回禁止或不存在。接口路径和请求模型见 08 API 文档。删除单个指标会删除 Metric、其口径以及对应 Chroma 向量；删除数据库会删除整个 graph_id 的 Metric、MetricCaliber、MetricImport 和指标向量。

## 7. 运维建议

- 指标文档通常比 schema 更具业务敏感性，应限制上传和 Neo4j 管理权限。
- schema 刷新不会重新解析或校验已发布指标，字段变更后应人工审核指标公式。
- 发布跨 Neo4j/Chroma 不是事务；若 Chroma 写入失败，指标仍可能存在于 Neo4j，但不会被语义检索命中。

