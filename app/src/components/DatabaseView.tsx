import { FormEvent, useState } from "react";
import { api } from "../api";
import type { DatabaseCredentials, DatabaseType, StreamEvent } from "../types";

const providers: Array<{ id: DatabaseType; name: string; detail: string }> = [
  { id: "postgresql", name: "PostgreSQL", detail: "默认端口 5432" },
  { id: "mysql", name: "MySQL", detail: "默认端口 3306" },
  { id: "snowflake", name: "Snowflake", detail: "Account + Warehouse" },
];

const initialCredentials: DatabaseCredentials = {
  database_type: "postgresql", host: "", port: 5432, username: "", password: "",
  account: "", warehouse: "", role: "",
};

export function DatabaseView({ graphs, selected, onSelect, onRefresh }: {
  graphs: string[]; selected: string; onSelect: (graph: string) => void; onRefresh: () => Promise<void>;
}) {
  const [credentials, setCredentials] = useState<DatabaseCredentials>(initialCredentials);
  const [databases, setDatabases] = useState<string[]>([]);
  const [database, setDatabase] = useState("");
  const [schemaName, setSchemaName] = useState("PUBLIC");
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function chooseProvider(databaseType: DatabaseType) {
    setCredentials({ ...initialCredentials, database_type: databaseType, port: databaseType === "postgresql" ? 5432 : databaseType === "mysql" ? 3306 : undefined });
    setDatabases([]); setDatabase(""); setError(""); setEvents([]);
  }

  async function discover(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(""); setEvents([]); setDatabases([]); setDatabase("");
    try {
      const items = await api.discoverDatabases(credentials);
      setDatabases(items);
      if (items.length === 0) setError("连接成功，但当前账户没有可访问的数据库。");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "数据库发现失败"); }
    finally { setBusy(false); }
  }

  async function connect() {
    if (!database) return;
    setBusy(true); setError(""); setEvents([]);
    try {
      let succeeded = false;
      let streamError = "";
      await api.connectDatabase({ ...credentials, database, schema_name: schemaName }, (item) => {
        setEvents((current) => [...current, item]);
        if (item.type === "final_result" && item.success === true) succeeded = true;
        if (item.type === "error") streamError = item.message || "数据库连接失败";
      });
      if (!succeeded) throw new Error(streamError || "数据库 Schema 加载未成功");
      await onRefresh(); onSelect(database); setCredentials((current) => ({ ...current, password: "" }));
    } catch (reason) { setError(reason instanceof Error ? reason.message : "数据库连接失败"); }
    finally { setBusy(false); }
  }

  const patch = (values: Partial<DatabaseCredentials>) => setCredentials((current) => ({ ...current, ...values }));
  const isSnowflake = credentials.database_type === "snowflake";

  return <div className="page-stack">
    <section className="page-intro compact"><div><p className="eyebrow accent">DATA SOURCES</p><h2>连接业务数据源</h2><p>选择引擎并填写连接信息，验证后直接选择可访问数据库。</p></div><span className="count-badge">{graphs.length} 个已连接数据库</span></section>
    <div className="two-column">
      <form className="panel connection-form" onSubmit={discover}>
        <div className="panel-heading"><div><p className="eyebrow">STEP 1</p><h3>服务器与凭据</h3></div></div>
        <div className="provider-grid">{providers.map((provider) => <button className={credentials.database_type === provider.id ? "provider-card selected" : "provider-card"} key={provider.id} type="button" onClick={() => chooseProvider(provider.id)}><strong>{provider.name}</strong><small>{provider.detail}</small></button>)}</div>
        {isSnowflake ? <><label>Account<input value={credentials.account} onChange={(event) => patch({ account: event.target.value })} placeholder="xy12345.ap-southeast-1" required /></label><div className="field-row"><label>Warehouse<input value={credentials.warehouse} onChange={(event) => patch({ warehouse: event.target.value })} required /></label><label>Role（可选）<input value={credentials.role} onChange={(event) => patch({ role: event.target.value })} /></label></div></> : <div className="field-row"><label>主机地址<input value={credentials.host} onChange={(event) => patch({ host: event.target.value })} placeholder="db.internal" required /></label><label>端口<input type="number" min={1} max={65535} value={credentials.port || ""} onChange={(event) => patch({ port: Number(event.target.value) })} required /></label></div>}
        <div className="field-row"><label>用户名<input value={credentials.username} onChange={(event) => patch({ username: event.target.value })} autoComplete="username" required /></label><label>密码<input type="password" value={credentials.password} onChange={(event) => patch({ password: event.target.value })} autoComplete="current-password" required /></label></div>
        <p className="field-hint">密码仅保存在当前页面内存中，不写入浏览器存储。</p>
        <button className="primary-button" disabled={busy} type="submit">{busy ? "正在验证…" : "验证并发现数据库"}</button>
        {databases.length > 0 && <div className="database-picker"><div><p className="eyebrow">STEP 2</p><h3>选择数据库</h3></div><div className="database-choice-grid">{databases.map((item) => <button className={database === item ? "database-choice selected" : "database-choice"} key={item} onClick={() => setDatabase(item)} type="button">{item}</button>)}</div>{isSnowflake && <label>Schema<input value={schemaName} onChange={(event) => setSchemaName(event.target.value)} /></label>}<button className="primary-button" disabled={busy || !database} type="button" onClick={() => void connect()}>{busy ? "正在加载 Schema…" : "连接所选数据库"}</button></div>}
        {error && <p className="form-error">{error}</p>}
        {events.length > 0 && <div className="event-log">{events.map((item, index) => <p key={`${item.type}-${index}`}><span />{item.message || item.type}</p>)}</div>}
      </form>
      <section className="panel"><div className="panel-heading"><div><p className="eyebrow">CONNECTIONS</p><h3>已连接数据库</h3></div><button className="quiet-button" onClick={() => void onRefresh()} type="button">刷新</button></div><div className="database-list">{graphs.length === 0 && <p className="empty-copy">还没有数据库。完成左侧两步连接后，它会出现在这里。</p>}{graphs.map((graph) => <button className={selected === graph ? "database-row selected" : "database-row"} key={graph} onClick={() => onSelect(graph)} type="button"><span className="db-symbol">DB</span><span><strong>{graph}</strong><small>Schema ready</small></span><b>›</b></button>)}</div></section>
    </div>
  </div>;
}
