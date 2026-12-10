/** Shapes of the Bella API's responses (see the backend's app/schemas). */

export type Role = "viewer" | "member" | "admin" | "owner";

export interface Workspace {
  id: string;
  name: string;
  role: Role;
  monthly_token_budget: number | null;
  /** Aggregates over fewer rows of data about people are hidden; null: the default. */
  min_group_size: number | null;
  created_at: string;
}

export interface Me {
  id: string;
  email: string | null;
  name: string | null;
  workspaces: Workspace[];
}

export type DatasetStatus = "uploaded" | "processing" | "ready" | "failed";

export interface Dataset {
  id: string;
  name: string;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  sheet_name: string | null;
  upload_group_id: string;
  status: DatasetStatus;
  connection_id: string | null;
  row_count: number | null;
  column_count: number | null;
  error_message: string | null;
  /** Personal data types in its columns (masked before reaching the AI model). */
  personal_data?: string[];
  created_at: string;
  updated_at: string;
}

export interface ProfileColumn {
  name: string;
  dtype: string;
  null_count: number;
  unique_count: number;
  numeric_text_share?: number;
  non_numeric_values?: string[];
  /** The personal data type this column holds (from the upload scan). */
  pii?: string;
}

export interface DatasetDetail extends Dataset {
  profile: {
    row_count: number;
    column_count: number;
    columns: ProfileColumn[];
    sample_rows: Record<string, unknown>[];
    pii_scanned?: boolean;
  } | null;
  source_query: string | null;
  /** Column descriptions written by people; Bella reads them with the profile. */
  column_notes?: Record<string, string> | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit?: number;
  offset?: number;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  message_count: number;
  /** Set when pinned; pinned conversations list first. */
  pinned_at?: string | null;
  created_at: string;
  last_activity_at: string;
}

export interface ToolCall {
  call_id: string;
  tool: string;
  arguments: Record<string, unknown>;
  output: string;
  /** The output as the AI model saw it, with personal data masked (when it differs). */
  model_output?: string;
  is_error: boolean;
  duration_ms: number;
}

/** Personal data masked before the model saw it: distinct values by entity type. */
export interface PrivacySummary {
  counts: Record<string, number>;
  total: number;
  /** Each masked value (partly hidden unless revealed). Absent while an answer is live. */
  values?: MaskedValue[];
  /** More values were masked than are listed. */
  truncated?: boolean;
  /** The question as the AI model received it. */
  question_seen?: string;
  revealed?: boolean;
}

export interface ReviewInfo {
  ok: boolean;
  issues: string[];
  /** The draft was revised to fix the issues. */
  revised: boolean;
}

export interface AnalysisRecord {
  mode: "deep";
  plan: string[];
  review: ReviewInfo | null;
}

export interface MaskedValue {
  token: string;
  value: string;
  entity: string;
  /** "column" (from a personal-data column), "name_recognition" or "pattern". */
  method: string;
  /** For "column": dataset.column. */
  detail: string | null;
  score: number;
}

export interface MaskedEntity {
  type: string;
  label: string;
  example: string;
}

export interface PrivacyPolicy {
  enabled: boolean;
  engine: string;
  masked: MaskedEntity[];
  not_masked: string[];
  min_group_size_default: number;
}

export interface PrivacyStats {
  days: number;
  answers_protected: number;
  values_masked: number;
  by_type: Record<string, number>;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  tool_calls: ToolCall[] | null;
  model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  latency_ms: number | null;
  cost_usd: string | null;
  error_message: string | null;
  artifact_ids: string[];
  /** Suggested next questions (answers only; null when there are none). */
  follow_ups?: string[] | null;
  /** Your own rating of this answer. */
  feedback?: Feedback | null;
  /** Personal data masked before the model saw it (null when protection was off). */
  privacy?: PrivacySummary | null;
  /** Deep analysis only: the plan followed and the self-review. */
  analysis?: AnalysisRecord | null;
  /** Set when Bella asked instead of answering (the content is the question). */
  clarification?: Clarification | null;
  created_at: string;
}

/** A clarifying question and the replies offered for it. */
export interface Clarification {
  question: string;
  options: string[];
}

export interface Feedback {
  rating: 1 | -1;
  comment: string | null;
}

export interface ConversationDetail {
  id: string;
  title: string | null;
  dataset_ids: string[];
  pinned_at?: string | null;
  created_at: string;
  updated_at: string;
  messages: Message[];
}

export interface Member {
  user_id: string;
  email: string | null;
  name: string | null;
  role: Role;
  joined_at: string;
}

export interface UsageRow {
  key: string | null;
  answers: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: string | null;
  unpriced_answers: number;
}

export interface UsageReport {
  start: string;
  end: string;
  group_by: string;
  total: UsageRow;
  groups: UsageRow[];
  monthly_token_budget: number | null;
  used_this_month: number;
}

export interface AuditEvent {
  id: string;
  created_at: string;
  actor_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  details: Record<string, unknown>;
}

export type ConnectionKind = "postgres" | "mysql" | "sqlserver";

export interface Connection {
  id: string;
  name: string;
  kind: ConnectionKind;
  host: string;
  port: number;
  database: string;
  username: string;
  options: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface AdminWorkspace {
  id: string;
  name: string;
  created_at: string;
  members: number;
  datasets: number;
  monthly_token_budget: number | null;
  tokens_this_month: number;
  /** The first owner's email: tells apart workspaces that share a name. */
  owner_email?: string | null;
}

export interface AdminUser {
  id: string;
  email: string | null;
  name: string | null;
  created_at: string;
  workspaces: number;
}

/** A workspace definition Bella applies when a question uses the term or a synonym. */
export interface GlossaryTerm {
  id: string;
  term: string;
  definition: string;
  synonyms: string[];
  created_at: string;
  updated_at: string;
}
