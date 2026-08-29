import type {
  AuthStatus,
  DatabaseConnection,
  DatabaseCredentials,
  Metric,
  MetricImportDetail,
  MetricImportSummary,
  StreamEvent,
  QueryHistoryItem,
  SchemaGraph,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api/v1";
const MESSAGE_DELIMITER = "|||FALKORDB_MESSAGE_BOUNDARY|||";

function cookie(name: string): string | undefined {
  const prefix = `${encodeURIComponent(name)}=`;
  const value = document.cookie.split("; ").find((entry) => entry.startsWith(prefix));
  return value ? decodeURIComponent(value.slice(prefix.length)) : undefined;
}

async function csrfToken(): Promise<string> {
  let token = cookie("csrf_token");
  if (!token) {
    await fetch(`${API_BASE}/auth-status`, { credentials: "include" });
    token = cookie("csrf_token");
  }
  return token || "";
}

async function responseError(response: Response): Promise<Error> {
  try {
    const payload = await response.json() as { detail?: string; error?: string };
    return new Error(payload.detail || payload.error || `请求失败 (${response.status})`);
  } catch {
    return new Error(`请求失败 (${response.status})`);
  }
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (!(init.body instanceof FormData) && init.body && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("x-csrf-token", await csrfToken());
  }
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
  if (!response.ok) throw await responseError(response);
  return response.json() as Promise<T>;
}

async function streamFetch(
  path: string,
  body: unknown,
  onEvent: (event: StreamEvent) => void,
): Promise<void> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    credentials: "include",
    headers: {
      "content-type": "application/json",
      "x-csrf-token": await csrfToken(),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await responseError(response);
  if (!response.body) throw new Error("浏览器不支持流式响应");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    let boundary = buffer.indexOf(MESSAGE_DELIMITER);
    while (boundary >= 0) {
      const raw = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + MESSAGE_DELIMITER.length);
      if (raw) onEvent(JSON.parse(raw) as StreamEvent);
      boundary = buffer.indexOf(MESSAGE_DELIMITER);
    }
    if (done) break;
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer.trim()) as StreamEvent);
}

export const api = {
  authStatus: () => apiFetch<AuthStatus>("/auth-status"),
  login: (email: string, password: string) => apiFetch<{ success: boolean }>("/login/email", {
    method: "POST", body: JSON.stringify({ email, password }),
  }),
  signup: (firstName: string, lastName: string, email: string, password: string, confirmPassword: string) =>
    apiFetch<{ success: boolean }>("/signup/email", {
      method: "POST", body: JSON.stringify({ firstName, lastName, email, password, confirmPassword }),
    }),
  logout: () => apiFetch<{ success: boolean }>("/logout", { method: "POST" }),
  listGraphs: () => apiFetch<string[]>("/graphs"),
  discoverDatabases: async (credentials: DatabaseCredentials) =>
    (await apiFetch<{ databases: string[] }>("/database/discover", {
      method: "POST", body: JSON.stringify(credentials),
    })).databases,
  connectDatabase: (connection: DatabaseConnection, onEvent: (event: StreamEvent) => void) =>
    streamFetch("/database", connection, onEvent),
  getSchema: (graphId: string) =>
    apiFetch<SchemaGraph>(`/graphs/${encodeURIComponent(graphId)}/data`),
  query: (graphId: string, question: string, onEvent: (event: StreamEvent) => void) =>
    streamFetch(`/graphs/${encodeURIComponent(graphId)}`, {
      chat: [question], result: [], use_memory: true, use_user_rules: true,
    }, onEvent),
  listMetrics: async (graphId: string) =>
    (await apiFetch<{ metrics: Metric[] }>(`/graphs/${encodeURIComponent(graphId)}/metrics`)).metrics,
  listMetricImports: async (graphId: string) =>
    (await apiFetch<{ imports: MetricImportSummary[] }>(`/graphs/${encodeURIComponent(graphId)}/metric-imports`)).imports,
  uploadMetricDocument: (graphId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<MetricImportDetail>(`/graphs/${encodeURIComponent(graphId)}/metric-imports`, {
      method: "POST", body: form,
    });
  },
  updateMetricImport: (graphId: string, importId: string, metrics: Metric[]) =>
    apiFetch<MetricImportDetail>(
      `/graphs/${encodeURIComponent(graphId)}/metric-imports/${encodeURIComponent(importId)}`,
      { method: "PUT", body: JSON.stringify({ metrics }) },
    ),
  publishMetricImport: (graphId: string, importId: string) =>
    apiFetch<MetricImportDetail>(
      `/graphs/${encodeURIComponent(graphId)}/metric-imports/${encodeURIComponent(importId)}/publish`,
      { method: "POST" },
    ),
  deleteMetricImport: (graphId: string, importId: string) =>
    apiFetch<{ deleted: boolean }>(
      `/graphs/${encodeURIComponent(graphId)}/metric-imports/${encodeURIComponent(importId)}`,
      { method: "DELETE" },
    ),
  listHistory: async (graphId?: string) =>
    (await apiFetch<{ items: QueryHistoryItem[] }>(
      `/history${graphId ? `?graph_id=${encodeURIComponent(graphId)}` : ""}`,
    )).items,
  historyDownloadUrl: (historyId: string) =>
    `${API_BASE}/history/${encodeURIComponent(historyId)}/download`,
};
