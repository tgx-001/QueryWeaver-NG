import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import type { Metric } from "../types";
import { GraphCanvas } from "./GraphCanvas";

export function MetricGraphView({ graphId, active }: { graphId: string; active: boolean }) {
  const [metrics, setMetrics] = useState<Metric[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!graphId) { setMetrics([]); return; }
    if (!active) return;
    api.listMetrics(graphId).then(setMetrics).catch((reason) => setError(reason instanceof Error ? reason.message : "指标图谱加载失败"));
  }, [graphId, active]);
  const graph = useMemo(() => {
    const nodes: Array<{ id: string; label: string; kind: "metric" | "caliber" | "column"; detail?: string }> = [];
    const links: Array<{ source: string; target: string }> = [];
    const seenColumns = new Set<string>();
    metrics.forEach((metric) => {
      const metricId = `metric:${metric.name}`; nodes.push({ id: metricId, label: metric.name, kind: "metric", detail: "指标" });
      metric.calibers.forEach((caliber) => {
        const caliberId = `${metricId}:caliber:${caliber.name}`; nodes.push({ id: caliberId, label: caliber.name, kind: "caliber", detail: "口径" }); links.push({ source: metricId, target: caliberId });
        caliber.referenced_columns.forEach((column) => {
          const columnId = `column:${column}`; if (!seenColumns.has(columnId)) { seenColumns.add(columnId); nodes.push({ id: columnId, label: column, kind: "column", detail: "字段" }); }
          links.push({ source: caliberId, target: columnId });
        });
      });
    });
    return { nodes, links };
  }, [metrics]);
  if (!graphId) return <section className="empty-state"><span>标</span><h2>选择数据库后查看业务指标图谱</h2><p>发布的指标、口径与引用字段会显示在这里。</p></section>;
  return <div className="page-stack"><section className="page-intro compact"><div><p className="eyebrow accent">METRIC GRAPH</p><h2>{graphId} 的业务语义关系</h2><p>从指标下钻到计算口径和引用字段。</p></div><span className="count-badge">{metrics.length} 个指标</span></section>{error && <p className="form-error">{error}</p>}{graph.nodes.length ? <GraphCanvas nodes={graph.nodes} links={graph.links} active={active} /> : <p className="empty-copy">还没有已发布的业务指标。</p>}</div>;
}
