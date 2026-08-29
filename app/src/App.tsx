import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { DatabaseView } from "./components/DatabaseView";
import { MetricsView } from "./components/MetricsView";
import { QueryView } from "./components/QueryView";
import { HistoryView } from "./components/HistoryView";
import { MetricGraphView } from "./components/MetricGraphView";
import { SchemaGraphView } from "./components/SchemaGraphView";
import type { User } from "./types";

type View = "query" | "databases" | "metrics" | "schemaGraph" | "metricGraph" | "history";
const views: Array<{ id: View; label: string; marker: string }> = [
  { id: "query", label: "数据问答", marker: "问" },
  { id: "databases", label: "数据源", marker: "库" },
  { id: "metrics", label: "指标知识", marker: "标" },
  { id: "schemaGraph", label: "Schema 图谱", marker: "图" },
  { id: "metricGraph", label: "指标图谱", marker: "径" },
  { id: "history", label: "历史查询", marker: "史" },
];

function App() {
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState<View>("query");
  const [graphs, setGraphs] = useState<string[]>([]);
  const [graphId, setGraphId] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);

  const refreshGraphs = useCallback(async () => {
    const items = await api.listGraphs();
    setGraphs(items);
    setGraphId((current) => current && items.includes(current) ? current : items[0] || "");
  }, []);

  useEffect(() => {
    api.authStatus()
      .then((status) => setUser(status.authenticated ? status.user || null : null))
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (user) void refreshGraphs();
    else { setGraphs([]); setGraphId(""); }
  }, [user, refreshGraphs]);

  async function logout() {
    await api.logout();
    setUser(null);
    setMenuOpen(false);
  }

  if (loading) return <div className="boot-screen"><span className="brand-mark">QW</span><p>正在建立安全会话…</p></div>;
  if (!user) return <AuthScreen onAuthenticated={setUser} />;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">QW</span><div><strong>QueryWeaver</strong><small>Semantic SQL Studio</small></div></div>
        <nav aria-label="主要导航">{views.map((item) => <button className={view === item.id ? "nav-item active" : "nav-item"} key={item.id} onClick={() => setView(item.id)} type="button"><span>{item.marker}</span>{item.label}</button>)}</nav>
        <div className="sidebar-foot"><span className="status-dot" /><div><strong>服务端模型</strong><small>OpenAI-compatible</small></div></div>
      </aside>
      <main>
        <header className="topbar">
          <div><p className="eyebrow">WORKSPACE / {graphId || "尚未选择数据库"}</p><h1>{views.find((item) => item.id === view)?.label}</h1></div>
          <div className="top-actions">
            <select className="database-pill" aria-label="当前数据库" value={graphId} onChange={(event) => setGraphId(event.target.value)}><option value="">选择数据库</option>{graphs.map((graph) => <option key={graph} value={graph}>{graph}</option>)}</select>
            <div className="account-menu"><button className="avatar" type="button" aria-label="账户菜单" onClick={() => setMenuOpen((open) => !open)}>{(user.name || user.email || "U").slice(0, 1).toUpperCase()}</button>{menuOpen && <div className="account-popover"><strong>{user.name || "已登录用户"}</strong><small>{user.email}</small><button type="button" onClick={() => void logout()}>退出登录</button></div>}</div>
          </div>
        </header>
        <section className="content">
          <div hidden={view !== "query"}><QueryView graphId={graphId} /></div>
          <div hidden={view !== "databases"}><DatabaseView graphs={graphs} selected={graphId} onSelect={setGraphId} onRefresh={refreshGraphs} /></div>
          <div hidden={view !== "metrics"}><MetricsView graphId={graphId} /></div>
          <div hidden={view !== "schemaGraph"}><SchemaGraphView graphId={graphId} active={view === "schemaGraph"} /></div>
          <div hidden={view !== "metricGraph"}><MetricGraphView graphId={graphId} active={view === "metricGraph"} /></div>
          <div hidden={view !== "history"}><HistoryView graphId={graphId} active={view === "history"} /></div>
        </section>
      </main>
    </div>
  );
}

export default App;
