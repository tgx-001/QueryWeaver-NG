import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { SchemaGraph } from "../types";
import { GraphCanvas } from "./GraphCanvas";

export function SchemaGraphView({ graphId, active }: { graphId: string; active: boolean }) {
  const [schema, setSchema] = useState<SchemaGraph>({ nodes: [], links: [] });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!graphId) { setSchema({ nodes: [], links: [] }); return; }
    if (!active) return;
    setLoading(true); setError("");
    api.getSchema(graphId)
      .then(setSchema)
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Schema 图谱加载失败"))
      .finally(() => setLoading(false));
  }, [graphId, active]);
  const nodes = useMemo(() => schema.nodes.map((node) => ({
    id: node.id, label: node.name, kind: "table" as const, detail: `${node.columns.length} 列`,
  })), [schema]);
  if (!graphId) return <GraphEmpty label="选择数据库后查看 Schema 图谱" />;
  return <div className="page-stack"><section className="page-intro compact"><div><p className="eyebrow accent">SCHEMA GRAPH</p><h2>{graphId} 的表关系</h2><p>节点代表数据表，连线代表外键引用关系。</p></div><span className="count-badge">{nodes.length} 张表</span></section>{error && <p className="form-error">{error}</p>}{loading ? <section className="graph-loading">正在读取 Schema 图谱…</section> : nodes.length > 0 ? <GraphCanvas nodes={nodes} links={schema.links} active={active} /> : <section className="empty-state compact-empty"><span>图</span><h2>没有可绘制的表</h2><p>请刷新数据库 Schema 后重试。</p></section>}</div>;
}

function GraphEmpty({ label }: { label: string }) { return <section className="empty-state"><span>图</span><h2>{label}</h2><p>可通过顶部数据库选择器切换图谱。</p></section>; }
