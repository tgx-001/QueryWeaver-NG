import { FormEvent, useState } from "react";
import { api } from "../api";
import type { User } from "../types";

export function AuthScreen({ onAuthenticated }: { onAuthenticated: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      if (mode === "login") {
        await api.login(String(form.get("email")), String(form.get("password")));
      } else {
        await api.signup(
          String(form.get("firstName")), String(form.get("lastName")),
          String(form.get("email")), String(form.get("password")),
          String(form.get("confirmPassword")),
        );
      }
      const status = await api.authStatus();
      if (!status.authenticated || !status.user) throw new Error("登录状态尚未建立");
      onAuthenticated(status.user);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "认证失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-story">
        <div className="brand auth-brand"><span className="brand-mark">QW</span><strong>QueryWeaver NG</strong></div>
        <div className="auth-copy">
          <p className="eyebrow accent">SEMANTIC SQL STUDIO</p>
          <h1>让每一次数据提问，都遵循真实的业务口径。</h1>
          <p>连接数据库，沉淀指标知识，用自然语言获得可解释、可执行的 SQL。</p>
        </div>
        <div className="auth-proof"><span>01</span>Schema 图谱<span>02</span>指标口径<span>03</span>动态重规划</div>
      </section>
      <section className="auth-panel">
        <form className="auth-form" onSubmit={submit}>
          <div><p className="eyebrow">WELCOME</p><h2>{mode === "login" ? "登录工作台" : "创建工作区账户"}</h2></div>
          {mode === "signup" && <div className="field-row">
            <label>名字<input name="firstName" autoComplete="given-name" required /></label>
            <label>姓氏<input name="lastName" autoComplete="family-name" required /></label>
          </div>}
          <label>邮箱<input type="email" name="email" autoComplete="email" placeholder="you@company.com" required /></label>
          <label>密码<input type="password" name="password" autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={8} required /></label>
          {mode === "signup" && <label>确认密码<input type="password" name="confirmPassword" autoComplete="new-password" minLength={8} required /></label>}
          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="primary-button wide" disabled={busy} type="submit">
            {busy ? "处理中…" : mode === "login" ? "登录" : "注册并进入"}
          </button>
          <button className="text-button" type="button" onClick={() => { setMode(mode === "login" ? "signup" : "login"); setError(""); }}>
            {mode === "login" ? "没有账户？创建一个" : "已有账户？返回登录"}
          </button>
          <small className="security-note">邮箱 Cookie 认证 · 不使用第三方 OAuth</small>
        </form>
      </section>
    </main>
  );
}
