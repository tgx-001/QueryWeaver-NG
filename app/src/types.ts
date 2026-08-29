export interface User {
  id: string;
  email: string;
  name?: string;
  picture?: string;
  provider?: string;
}

export interface AuthStatus {
  authenticated: boolean;
  user?: User;
}

export interface StreamEvent {
  type: string;
  message?: string;
  data?: unknown;
  final_response?: boolean;
  error_code?: string;
  sql_query?: string;
  operation_type?: string;
  round?: number;
  num_new_tables?: number;
  new_tables?: string[];
  [key: string]: unknown;
}

export interface MetricCaliber {
  name: string;
  definition: string;
  formula: string;
  sql_template: string;
  referenced_columns: string[];
  is_default: boolean;
}

export interface Metric {
  name: string;
  synonyms: string[];
  description: string;
  default_caliber: string | null;
  calibers: MetricCaliber[];
}

export interface MetricImportSummary {
  import_id: string;
  filename: string;
  content_type: string;
  sha256: string;
  status: "preview" | "published";
  metric_count: number;
  created_at: number;
  published_at: number | null;
}

export interface MetricImportDetail extends MetricImportSummary {
  metrics: Metric[];
}

export type DatabaseType = "postgresql" | "mysql" | "snowflake";

export interface DatabaseCredentials {
  database_type: DatabaseType;
  host: string;
  port?: number;
  username: string;
  password: string;
  account: string;
  warehouse: string;
  role: string;
}

export interface DatabaseConnection extends DatabaseCredentials {
  database: string;
  schema_name: string;
}

export interface SchemaNode {
  id: string;
  name: string;
  columns: Array<{ name: string; type?: string }>;
}

export interface SchemaGraph {
  nodes: SchemaNode[];
  links: Array<{ source: string; target: string }>;
}

export interface QueryHistoryItem {
  history_id: string;
  graph_id: string;
  question: string;
  sql_query: string;
  ai_response: string;
  row_count: number;
  preview: Array<Record<string, unknown>>;
  created_at: number;
  result_truncated: boolean;
}
