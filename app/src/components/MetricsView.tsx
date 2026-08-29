import { ChangeEvent, useEffect, useState } from "react";
import { api } from "../api";
import type { Metric, MetricImportDetail, MetricImportSummary } from "../types";

export function MetricsView({ graphId }: { graphId: string }) {
  const [metrics, setMetrics] = useState<Metric[]>([]);
  const [imports, setImports] = useState<MetricImportSummary[]>([]);
  const [preview, setPreview] = useState<MetricImportDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function refresh() {
    if (!graphId) { setMetrics([]); setImports([]); return; }
    try {
      const [metricItems, importItems] = await Promise.all([api.listMetrics(graphId), api.listMetricImports(graphId)]);
      setMetrics(metricItems); setImports(importItems);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "指标数据加载失败"); }
  }
  useEffect(() => { void refresh(); }, [graphId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file || !graphId) return;
    setBusy(true); setError("");
    try { setPreview(await api.uploadMetricDocument(graphId, file)); await refresh(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "文件导入失败"); }
    finally { setBusy(false); event.target.value = ""; }
  }

  function patchMetric(index: number, patch: Partial<Metric>) {
    if (!preview) return;
    const next = [...preview.metrics]; next[index] = { ...next[index], ...patch };
    setPreview({ ...preview, metrics: next, metric_count: next.length });
  }

  async function savePreview() {
    if (!preview || !graphId) return;
    setBusy(true); setError("");
    try { setPreview(await api.updateMetricImport(graphId, preview.import_id, preview.metrics)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "草稿保存失败"); }
    finally { setBusy(false); }
  }

  async function publish() {
    if (!preview || !graphId) return;
    setBusy(true); setError("");
    try {
      await api.updateMetricImport(graphId, preview.import_id, preview.metrics);
      setPreview(await api.publishMetricImport(graphId, preview.import_id));
      await refresh();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "发布失败"); }
    finally { setBusy(false); }
  }

  if (!graphId) return <section className="empty-state"><span>标</span><h2>选择数据库后导入指标</h2><p>每份指标知识都严格绑定到一个数据库 Schema。</p></section>;

  return (
    <div className="metrics-layout">
      <section className="hero-card"><div><p className="eyebrow accent">BUSINESS SEMANTICS</p><h2>把指标口径，变成可靠的 SQL 上下文。</h2><p>上传指标字典或规范文档。系统提取指标、公式与引用字段，经你确认后才进入正式知识层。</p></div><div className="metric-stat"><strong>{metrics.length}</strong><span>已发布指标</span></div></section>
      <div className="section-heading"><div><p className="eyebrow">IMPORT WORKFLOW</p><h3>导入业务指标</h3></div><span className="step-chip">预览后发布</span></div>
      <label className={busy ? "upload-zone busy" : "upload-zone"}><input type="file" accept=".md,.txt,.csv,.pdf,.docx,.xlsx" onChange={(event) => void upload(event)} disabled={busy} /><span className="upload-icon">＋</span><strong>{busy ? "正在提取指标，请稍候…" : "拖入指标文件，或点击选择"}</strong><small>PDF · DOCX · XLSX · CSV · Markdown · TXT，单文件不超过 20 MB</small></label>
      {error && <p className="form-error">{error}</p>}
      {preview && <section className="preview-panel"><div className="panel-heading"><div><p className="eyebrow">EXTRACTION PREVIEW</p><h3>{preview.filename}</h3><small>{preview.metric_count} 个指标 · {preview.status === "published" ? "已发布" : "待审核"}</small></div>{preview.status === "preview" && <div className="button-row"><button className="quiet-button" onClick={() => void savePreview()} disabled={busy} type="button">保存草稿</button><button className="primary-button" onClick={() => void publish()} disabled={busy || preview.metrics.length === 0} type="button">确认发布</button></div>}</div><div className="preview-list">{preview.metrics.length === 0 && <p className="empty-copy">文档中没有提取到业务指标，请检查内容后重新上传。</p>}{preview.metrics.map((metric, index) => <MetricEditor metric={metric} key={`${metric.name}-${index}`} onChange={(patch) => patchMetric(index, patch)} />)}</div></section>}
      <section><div className="section-heading"><div><p className="eyebrow">PUBLISHED KNOWLEDGE</p><h3>正式指标</h3></div><span className="muted-count">{imports.length} 个导入批次</span></div><div className="knowledge-grid">{metrics.length === 0 && <p className="empty-copy">还没有正式指标。上传并确认第一份指标文档。</p>}{metrics.map((metric) => <article className="knowledge-card" key={metric.name}><div className="card-top"><span className="tag">{metric.calibers.length} 个口径</span><span>{metric.synonyms.slice(0, 2).join(" · ")}</span></div><h4>{metric.name}</h4><p>{metric.description || "暂无指标描述"}</p><div className="caliber"><span>{metric.default_caliber ? "默认口径" : "需要消歧"}</span><strong>{metric.default_caliber || "未设置"}</strong><small>{metric.calibers[0]?.formula || "尚未填写公式"}</small></div></article>)}</div></section>
    </div>
  );
}

function MetricEditor({ metric, onChange }: { metric: Metric; onChange: (patch: Partial<Metric>) => void }) {
  return <article className="metric-editor"><div className="field-row"><label>指标名称<input value={metric.name} onChange={(event) => onChange({ name: event.target.value })} /></label><label>默认口径<input value={metric.default_caliber || ""} onChange={(event) => onChange({ default_caliber: event.target.value || null })} placeholder="无默认口径时留空" /></label></div><label>别名<input value={metric.synonyms.join(", ")} onChange={(event) => onChange({ synonyms: event.target.value.split(/[,，]/).map((item) => item.trim()).filter(Boolean) })} /></label><label>指标定义<textarea rows={2} value={metric.description} onChange={(event) => onChange({ description: event.target.value })} /></label><div className="caliber-editor-list">{metric.calibers.map((caliber, index) => <div className="caliber-editor" key={`${caliber.name}-${index}`}><div className="field-row"><label>口径名称<input value={caliber.name} onChange={(event) => { const next = [...metric.calibers]; next[index] = { ...caliber, name: event.target.value }; onChange({ calibers: next }); }} /></label><label>引用字段<input value={caliber.referenced_columns.join(", ")} onChange={(event) => { const next = [...metric.calibers]; next[index] = { ...caliber, referenced_columns: event.target.value.split(/[,，]/).map((item) => item.trim()).filter(Boolean) }; onChange({ calibers: next }); }} /></label></div><label>口径定义<input value={caliber.definition} onChange={(event) => { const next = [...metric.calibers]; next[index] = { ...caliber, definition: event.target.value }; onChange({ calibers: next }); }} /></label><label>计算公式<textarea rows={2} value={caliber.formula} onChange={(event) => { const next = [...metric.calibers]; next[index] = { ...caliber, formula: event.target.value }; onChange({ calibers: next }); }} /></label><label>SQL 模板<textarea className="mono-input" rows={3} value={caliber.sql_template} onChange={(event) => { const next = [...metric.calibers]; next[index] = { ...caliber, sql_template: event.target.value }; onChange({ calibers: next }); }} /></label></div>)}</div></article>;
}
