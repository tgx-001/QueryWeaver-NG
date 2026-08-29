import { FormEvent, useMemo, useState } from "react";
import { api } from "../api";
import type { StreamEvent } from "../types";
import { PreviewTable } from "./HistoryView";

export function QueryView({ graphId }: { graphId: string }) {
  const [question, setQuestion] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sql = useMemo(() => events.findLast((item) => item.type === "sql_query")?.data, [events]);
  const answer = useMemo(() => events.findLast((item) => item.type === "ai_response")?.message, [events]);
  const streamedError = useMemo(() => events.findLast((item) => item.type === "error")?.message, [events]);
  const results = useMemo(() => {
    const data = events.findLast((item) => item.type === "query_result")?.data;
    return Array.isArray(data) ? data.filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === "object" && !Array.isArray(row)).slice(0, 20) : [];
  }, [events]);

  async function ask(event: FormEvent) {
    event.preventDefault();
    if (!graphId || !question.trim()) return;
    const value = question.trim();
    setSubmitted(value); setQuestion(""); setEvents([]); setError(""); setBusy(true);
    try { await api.query(graphId, value, (item) => setEvents((current) => [...current, item])); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "查询失败"); }
    finally { setBusy(false); }
  }

  if (!graphId) return <EmptyDatabase />;
  return (
    <div className="query-layout">
      <section className="conversation">
        <div className="query-welcome"><p className="eyebrow accent">ASK YOUR DATA</p><h2>今天想从 {graphId} 了解什么？</h2><p>系统会结合 Schema、指标口径和历史记忆生成 SQL。</p></div>
        {submitted && <div className="message user-message"><span>你</span><p>{submitted}</p></div>}
        {events.length > 0 && <div className="reasoning-strip">{events.filter((item) => ["reasoning_step", "schema_reexploration", "followup_questions"].includes(item.type)).map((item, index) => <div key={`${item.type}-${index}`}><span className={item.type === "schema_reexploration" ? "pulse lime" : "pulse"} /><p>{item.message || (item.type === "schema_reexploration" ? `第 ${item.round} 轮补查：新增 ${item.num_new_tables} 张表` : item.type)}</p></div>)}</div>}
        {sql != null && <div className="sql-card"><div><span>GENERATED SQL</span><button type="button" onClick={() => void navigator.clipboard.writeText(String(sql))}>复制</button></div><pre>{String(sql)}</pre></div>}
        {answer && <div className="message ai-message"><span>QW</span><p>{answer}</p></div>}
        {results.length > 0 && <section className="result-preview"><div className="panel-heading"><div><p className="eyebrow">RESULT PREVIEW</p><h3>示例数据</h3></div><span className="muted-count">前 {results.length} 行</span></div><PreviewTable rows={results} /></section>}
        {(error || streamedError) && <p className="form-error">{error || streamedError}</p>}
      </section>
      <form className="question-box" onSubmit={ask}><textarea aria-label="数据问题" placeholder="例如：按登录口径查询上周每天的日活趋势" value={question} onChange={(event) => setQuestion(event.target.value)} rows={2} /><button className="send-button" disabled={busy || !question.trim()} type="submit">{busy ? "分析中" : "提问"}</button><small>当前数据库：{graphId}</small></form>
    </div>
  );
}

function EmptyDatabase() {
  return <section className="empty-state"><span>DB</span><h2>先选择一个数据库</h2><p>前往“数据源”连接数据库，然后开始自然语言查询。</p></section>;
}
