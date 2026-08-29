import { useEffect, useState } from "react";
import { api } from "../api";
import type { QueryHistoryItem } from "../types";

export function HistoryView({ graphId, active }: { graphId: string; active: boolean }) {
  const [items, setItems] = useState<QueryHistoryItem[]>([]);
  const [expanded, setExpanded] = useState<string>("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (active) api.listHistory(graphId || undefined).then(setItems).catch((reason) => setError(reason instanceof Error ? reason.message : "历史查询加载失败"));
  }, [graphId, active]);
  return <div className="page-stack"><section className="page-intro compact"><div><p className="eyebrow accent">QUERY ARCHIVE</p><h2>成功查询历史</h2><p>查看问题、生成 SQL、示例结果，并下载留存的 CSV。</p></div><span className="count-badge">{items.length} 条记录</span></section>{error && <p className="form-error">{error}</p>}<div className="history-list">{items.length === 0 && <p className="empty-copy">当前范围内还没有成功查询。</p>}{items.map((item) => <article className="history-card" key={item.history_id}><button type="button" onClick={() => setExpanded(expanded === item.history_id ? "" : item.history_id)}><span><small>{new Date(item.created_at).toLocaleString()} · {item.graph_id}</small><strong>{item.question}</strong></span><b>{item.row_count} 行</b></button>{expanded === item.history_id && <div className="history-detail"><pre>{item.sql_query}</pre><p>{item.ai_response}</p><PreviewTable rows={item.preview} /><a className="primary-button download-button" href={api.historyDownloadUrl(item.history_id)}>下载 CSV</a></div>}</article>)}</div></div>;
}

export function PreviewTable({ rows }: { rows: Array<Record<string, unknown>> }) {
  if (!rows.length) return <p className="empty-copy">查询成功，但结果集为空。</p>;
  const columns = Object.keys(rows[0]);
  return <div className="result-table-wrap"><table><thead><tr>{columns.map((column) => <th key={column}>{column}</th>)}</tr></thead><tbody>{rows.slice(0, 20).map((row, index) => <tr key={index}>{columns.map((column) => <td key={column}>{formatCell(row[column])}</td>)}</tr>)}</tbody></table></div>;
}

function formatCell(value: unknown): string { return value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value); }
