/**
 * The chat's pure state model: an in-progress turn built from stream events, and the step
 * timeline shared by live turns and saved messages. No React here, so it is unit-tested.
 */
import type { StreamEvent } from "@/api/sse";
import type { Clarification, Message, PrivacySummary, ReviewInfo } from "@/api/types";

export type StepStatus = "running" | "done" | "failed";

/** One tool call the agent made, as shown in the step timeline. */
export interface Step {
  kind: "step";
  callId: string;
  tool: string;
  args: Record<string, unknown>;
  output?: string;
  durationMs?: number;
  status: StepStatus;
  /** The output as the AI model saw it (saved answers; when personal data was masked). */
  modelOutput?: string;
}

/** Text the model wrote before deciding to keep working (an `answer_reset` draft). */
export interface Note {
  kind: "note";
  id: string;
  text: string;
}

export type TimelineEntry = Step | Note;

/** A chart (or other artifact). `callId` links it to the step that made it, when known. */
export interface ArtifactRef {
  id: string;
  callId: string | null;
  filename?: string;
  contentType?: string;
}

export interface AnswerInfo {
  messageId: string;
  content: string;
  model: string | null;
  verified: boolean;
  artifactIds: string[];
  promptTokens: number | null;
  completionTokens: number | null;
  latencyMs: number | null;
  costUsd: string | null;
  /** Set when Bella asked a clarifying question instead of answering. */
  clarification: Clarification | null;
}

export interface LiveTurn {
  question: string;
  startedAt: number;
  userMessageId: string | null;
  timeline: TimelineEntry[];
  /** The answer text streamed so far (cleared by `answer_reset`, replaced by `answer`). */
  draft: string;
  artifacts: ArtifactRef[];
  answer: AnswerInfo | null;
  error: string | null;
  /** Suggested next questions, sent after the answer. */
  followUps: string[];
  /** Personal data masked so far (null until the first report, or when protection is off). */
  privacy: PrivacySummary | null;
  /** Deep analysis: the plan, then the self-review. */
  plan: string[];
  review: ReviewInfo | null;
  done: boolean;
}

export function newLiveTurn(question: string, startedAt: number): LiveTurn {
  return {
    question,
    startedAt,
    userMessageId: null,
    timeline: [],
    draft: "",
    artifacts: [],
    answer: null,
    error: null,
    followUps: [],
    privacy: null,
    plan: [],
    review: null,
    done: false,
  };
}

/** The saved error of a turn the user stopped (the server's wording, app/services/turns.py). */
export const STOPPED_MESSAGE = "You stopped this answer.";

/** Longest narration note kept from a discarded draft. */
export const NOTE_MAX_CHARS = 400;

export function toNoteText(draft: string): string {
  const text = draft.trim().replace(/\s+/g, " ");
  return text.length > NOTE_MAX_CHARS ? `${text.slice(0, NOTE_MAX_CHARS - 1).trimEnd()}…` : text;
}

const str = (value: unknown): string => (typeof value === "string" ? value : "");
const num = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toClarification(value: unknown): Clarification | null {
  if (!isRecord(value) || !Array.isArray(value.options)) return null;
  const options = value.options.map(String).filter(Boolean);
  return options.length > 0 ? { question: str(value.question), options } : null;
}

/** Apply one stream event to the in-progress turn. Never mutates `turn`. */
export function applyEvent(turn: LiveTurn, { event, data }: StreamEvent): LiveTurn {
  switch (event) {
    case "message_start":
      return { ...turn, userMessageId: str(data.user_message_id) || turn.userMessageId };
    case "tool_call": {
      const step: Step = {
        kind: "step",
        callId: String(data.call_id ?? ""),
        tool: String(data.tool ?? "tool"),
        args: isRecord(data.arguments) ? data.arguments : {},
        status: "running",
      };
      return { ...turn, timeline: [...turn.timeline, step] };
    }
    case "tool_result":
      return {
        ...turn,
        timeline: turn.timeline.map((entry) =>
          entry.kind === "step" && entry.callId === data.call_id
            ? {
                ...entry,
                output: str(data.output),
                durationMs: num(data.duration_ms) ?? undefined,
                status: data.is_error ? "failed" : "done",
              }
            : entry,
        ),
      };
    case "artifact": {
      const id = str(data.artifact_id);
      if (!id || turn.artifacts.some((a) => a.id === id)) return turn;
      const artifact: ArtifactRef = {
        id,
        callId: str(data.call_id) || null,
        filename: str(data.filename) || undefined,
        contentType: str(data.content_type) || undefined,
      };
      return { ...turn, artifacts: [...turn.artifacts, artifact] };
    }
    case "answer_delta":
      return { ...turn, draft: turn.draft + str(data.text) };
    case "answer_reset": {
      const text = toNoteText(turn.draft);
      if (!text) return turn.draft ? { ...turn, draft: "" } : turn;
      const note: Note = { kind: "note", id: `note-${turn.timeline.length}`, text };
      return { ...turn, draft: "", timeline: [...turn.timeline, note] };
    }
    case "note": {
      // Narration the server held back (never part of the draft): straight to the steps.
      const text = toNoteText(str(data.text));
      if (!text) return turn;
      const note: Note = { kind: "note", id: `note-${turn.timeline.length}`, text };
      return { ...turn, timeline: [...turn.timeline, note] };
    }
    case "answer": {
      const artifactIds = Array.isArray(data.artifact_ids) ? data.artifact_ids.map(String) : [];
      const answer: AnswerInfo = {
        messageId: str(data.message_id),
        content: str(data.content),
        model: str(data.model) || null,
        verified: Boolean(data.verified),
        artifactIds,
        promptTokens: num(data.prompt_tokens),
        completionTokens: num(data.completion_tokens),
        latencyMs: num(data.latency_ms),
        costUsd: data.cost_usd === null || data.cost_usd === undefined ? null : String(data.cost_usd),
        clarification: toClarification(data.clarification),
      };
      // Artifacts the stream did not announce (for example after a replay) still show.
      const known = new Set(turn.artifacts.map((a) => a.id));
      const extra = artifactIds
        .filter((id) => !known.has(id))
        .map((id): ArtifactRef => ({ id, callId: null }));
      return { ...turn, draft: "", answer, artifacts: [...turn.artifacts, ...extra] };
    }
    case "error":
      return { ...turn, draft: "", error: str(data.message) || "Something went wrong." };
    case "privacy": {
      const counts = isRecord(data.counts) ? data.counts : {};
      const clean: Record<string, number> = {};
      for (const [type, count] of Object.entries(counts)) if (typeof count === "number") clean[type] = count;
      return { ...turn, privacy: { counts: clean, total: num(data.total) ?? 0 } };
    }
    case "plan":
      return { ...turn, plan: Array.isArray(data.steps) ? data.steps.map(String) : [] };
    case "review":
      return {
        ...turn,
        review: {
          ok: Boolean(data.ok),
          issues: Array.isArray(data.issues) ? data.issues.map(String) : [],
          revised: Boolean(data.revised),
        },
      };
    case "follow_ups": {
      const questions = Array.isArray(data.questions) ? data.questions.map(String).filter(Boolean) : [];
      return { ...turn, followUps: questions.slice(0, 3) };
    }
    case "done":
      return { ...turn, done: true };
    default:
      return turn;
  }
}

/** The timeline of a saved assistant message. */
export function stepsFromMessage(message: Message): Step[] {
  return (message.tool_calls ?? []).map((call) => ({
    kind: "step",
    callId: call.call_id,
    tool: call.tool,
    args: isRecord(call.arguments) ? call.arguments : {},
    output: call.output,
    durationMs: call.duration_ms,
    status: call.is_error ? "failed" : "done",
    modelOutput: call.model_output,
  }));
}

/** Whether a saved answer is backed by code that ran (the live `answer` event says it directly). */
export function isVerifiedMessage(message: Message): boolean {
  return (message.tool_calls ?? []).some((c) => c.tool === "run_python" && !c.is_error);
}

export function codeOf(step: Step): string | null {
  return typeof step.args.code === "string" ? step.args.code : null;
}

/** "0.4 s", "12.3 s", "2 min 5 s". */
export function formatDuration(ms: number): string {
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}

const CHART_CODE = /\bshow_chart\s*\(|\bplt\.|\.savefig\s*\(/;

/**
 * Whether a step produced a chart. Live turns link artifacts to calls; saved messages do
 * not, so there it is inferred from the code when the message has charts.
 */
export function stepMadeChart(step: Step, artifacts: readonly ArtifactRef[]): boolean {
  if (step.tool !== "run_python" || step.status !== "done") return false;
  if (artifacts.some((a) => a.callId === step.callId)) return true;
  const unlinked = artifacts.some((a) => a.callId === null);
  return unlinked && CHART_CODE.test(codeOf(step) ?? "");
}

/** "- claims_clean: saved as df_claims_clean (…)" lines of a run's output (app/agent/tools.py). */
const SAVED_TABLE = /^- [a-z][a-z0-9_]*: saved as (df_\w+) /gm;

/** The variables of the tables a step saved for later questions (`save_table`). */
export function savedTablesOf(step: Step): string[] {
  if (step.tool !== "run_python" || step.status !== "done" || !step.output) return [];
  return Array.from(step.output.matchAll(SAVED_TABLE), (match) => match[1] ?? "").filter(Boolean);
}

export interface StepLabel {
  title: string;
  detail: string | null;
}

/** Human label for a step: "Looked up datasets", "Inspected sales.csv", "Ran code" (1.2 s). */
export function describeStep(step: Step, madeChart = false, savedTables: readonly string[] = []): StepLabel {
  const running = step.status === "running";
  const failed = step.status === "failed";
  const detail = step.durationMs !== undefined && !running ? formatDuration(step.durationMs) : null;
  switch (step.tool) {
    case "list_datasets":
      return { title: running ? "Looking up datasets" : "Looked up datasets", detail };
    case "describe_dataset": {
      const name = typeof step.args.dataset === "string" ? step.args.dataset : "a dataset";
      return { title: running ? `Inspecting ${name}` : `Inspected ${name}`, detail };
    }
    case "run_python":
      if (running) return { title: "Running code", detail };
      if (failed) return { title: "Code hit an error", detail };
      if (madeChart) return { title: "Built a chart", detail };
      if (savedTables.length === 1) return { title: `Saved table ${savedTables[0]}`, detail };
      if (savedTables.length > 1) return { title: `Saved ${savedTables.length} tables`, detail };
      return { title: "Ran code", detail };
    default:
      return { title: running ? `Using ${step.tool}` : `Used ${step.tool}`, detail };
  }
}

/** Header for a timeline: "Working…" while live, "Worked through 4 steps" after. */
export function timelineSummary(steps: readonly Step[], live: boolean, elapsedMs?: number): string {
  if (live) return steps.length === 0 ? "Thinking" : "Working";
  const count = `${steps.length} ${steps.length === 1 ? "step" : "steps"}`;
  return elapsedMs !== undefined ? `Worked through ${count} in ${formatDuration(elapsedMs)}` : `Worked through ${count}`;
}

/** The Python variable the agent gives a dataset (``df_`` + its name in snake case). */
export function datasetVariable(name: string): string {
  const slug = name.replace(/[^0-9a-zA-Z]+/g, "_").replace(/^_+|_+$/g, "").toLowerCase();
  return `df_${slug || "data"}`;
}

/**
 * The datasets an answer's code actually used: those whose variable (or a de-duplicated
 * ``_2``-style variant) appears in a successful run_python call. Order follows `datasets`.
 */
export function datasetsUsed<T extends { name: string }>(
  steps: readonly TimelineEntry[],
  datasets: readonly T[],
): T[] {
  const code = steps
    .filter((e): e is Step => e.kind === "step" && e.tool === "run_python" && e.status === "done")
    .map((e) => (typeof e.args.code === "string" ? e.args.code : ""))
    .join("\n");
  if (!code) return [];
  // Variables are only letters, digits and underscores, so they need no regex escaping.
  return datasets.filter((d) => new RegExp(`\\b${datasetVariable(d.name)}(?:_\\d+)?\\b`).test(code));
}
