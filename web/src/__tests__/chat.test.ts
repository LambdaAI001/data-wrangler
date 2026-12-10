import type { StreamEvent } from "../api/sse";
import type { Message } from "../api/types";
import {
  applyEvent,
  describeStep,
  formatDuration,
  isVerifiedMessage,
  newLiveTurn,
  NOTE_MAX_CHARS,
  savedTablesOf,
  stepMadeChart,
  stepsFromMessage,
  timelineSummary,
  type LiveTurn,
  type Step,
} from "../features/chat/turn";

const empty = newLiveTurn("q", 1000);

function play(events: StreamEvent[], from: LiveTurn = empty): LiveTurn {
  return events.reduce(applyEvent, from);
}

const ev = (event: string, data: Record<string, unknown> = {}): StreamEvent => ({ event, data });

describe("applyEvent", () => {
  it("records the user message id from message_start", () => {
    expect(play([ev("message_start", { user_message_id: "u1" })]).userMessageId).toBe("u1");
  });

  it("adds a running step on tool_call and completes it on tool_result", () => {
    let turn = play([ev("tool_call", { call_id: "c1", tool: "run_python", arguments: { code: "1+1" } })]);
    expect(turn.timeline).toEqual([
      { kind: "step", callId: "c1", tool: "run_python", args: { code: "1+1" }, status: "running" },
    ]);
    turn = applyEvent(turn, ev("tool_result", { call_id: "c1", output: "2", is_error: false, duration_ms: 1234 }));
    expect(turn.timeline[0]).toMatchObject({ output: "2", status: "done", durationMs: 1234 });
  });

  it("marks failed steps", () => {
    const turn = play([
      ev("tool_call", { call_id: "c1", tool: "run_python", arguments: {} }),
      ev("tool_result", { call_id: "c1", output: "Traceback", is_error: true, duration_ms: 5 }),
    ]);
    expect(turn.timeline[0]).toMatchObject({ status: "failed" });
  });

  it("streams answer_delta into the draft", () => {
    const turn = play([ev("answer_delta", { text: "Sales rose " }), ev("answer_delta", { text: "12%." })]);
    expect(turn.draft).toBe("Sales rose 12%.");
  });

  it("answer_reset clears the draft and keeps it as a narration note", () => {
    const turn = play([
      ev("answer_delta", { text: "Let me  check\n the data first." }),
      ev("answer_reset"),
      ev("tool_call", { call_id: "c1", tool: "list_datasets", arguments: {} }),
    ]);
    expect(turn.draft).toBe("");
    expect(turn.timeline[0]).toEqual({ kind: "note", id: "note-0", text: "Let me check the data first." });
    expect(turn.timeline[1]).toMatchObject({ kind: "step", callId: "c1" });
  });

  it("note events go straight to the steps, never the draft", () => {
    const turn = play([
      ev("note", { text: "Checking  the\n totals row." }),
      ev("tool_call", { call_id: "c1", tool: "run_python", arguments: {} }),
      ev("note", { text: "   " }),
    ]);
    expect(turn.draft).toBe("");
    expect(turn.timeline).toEqual([
      { kind: "note", id: "note-0", text: "Checking the totals row." },
      expect.objectContaining({ kind: "step", callId: "c1" }),
    ]);
  });

  it("answer_reset with no draft changes nothing; whitespace drafts are dropped without a note", () => {
    expect(applyEvent(empty, ev("answer_reset"))).toBe(empty);
    const turn = play([ev("answer_delta", { text: "  \n" }), ev("answer_reset")]);
    expect(turn.draft).toBe("");
    expect(turn.timeline).toEqual([]);
  });

  it("truncates long notes", () => {
    const turn = play([ev("answer_delta", { text: "x".repeat(NOTE_MAX_CHARS + 50) }), ev("answer_reset")]);
    const note = turn.timeline[0];
    expect(note?.kind === "note" && note.text.length).toBe(NOTE_MAX_CHARS);
    expect(note?.kind === "note" && note.text.endsWith("…")).toBe(true);
  });

  it("records artifacts with their call, once", () => {
    const artifact = ev("artifact", {
      call_id: "c1",
      artifact_id: "a1",
      filename: "chart.vl.json",
      content_type: "application/vnd.vegalite.v5+json",
    });
    const turn = play([artifact, artifact]);
    expect(turn.artifacts).toEqual([
      { id: "a1", callId: "c1", filename: "chart.vl.json", contentType: "application/vnd.vegalite.v5+json" },
    ]);
  });

  it("the answer event is authoritative: it replaces the draft and adds unseen artifacts", () => {
    const turn = play([
      ev("artifact", { call_id: "c1", artifact_id: "a1" }),
      ev("answer_delta", { text: "draft text" }),
      ev("answer", {
        message_id: "m1",
        content: "Final answer",
        model: "nim/model",
        verified: true,
        artifact_ids: ["a1", "a2"],
        prompt_tokens: 100,
        completion_tokens: 20,
        latency_ms: 4200,
        cost_usd: "0.0012",
      }),
      ev("done"),
    ]);
    expect(turn.draft).toBe("");
    expect(turn.answer).toMatchObject({ messageId: "m1", content: "Final answer", verified: true, costUsd: "0.0012" });
    expect(turn.artifacts.map((a) => a.id)).toEqual(["a1", "a2"]);
    expect(turn.done).toBe(true);
  });

  it("records errors (dropping any draft) and ignores unknown events", () => {
    const turn = play([ev("answer_delta", { text: "half" }), ev("error", { message: "Model unavailable" })]);
    expect(turn.error).toBe("Model unavailable");
    expect(turn.draft).toBe("");
    expect(applyEvent(turn, ev("heartbeat"))).toBe(turn);
  });

  it("does not mutate the previous turn", () => {
    const before = structuredClone(empty);
    play([
      ev("tool_call", { call_id: "c1", tool: "run_python", arguments: {} }),
      ev("answer_delta", { text: "x" }),
      ev("artifact", { artifact_id: "a1" }),
    ]);
    expect(empty).toEqual(before);
  });
});

const step = (over: Partial<Step>): Step => ({
  kind: "step",
  callId: "c1",
  tool: "run_python",
  args: {},
  status: "done",
  ...over,
});

describe("step labels", () => {
  it.each([
    [step({ tool: "list_datasets", status: "running" }), false, "Looking up datasets"],
    [step({ tool: "list_datasets" }), false, "Looked up datasets"],
    [step({ tool: "describe_dataset", args: { dataset: "sales.csv" } }), false, "Inspected sales.csv"],
    [step({ status: "running" }), false, "Running code"],
    [step({}), false, "Ran code"],
    [step({}), true, "Built a chart"],
    [step({ status: "failed" }), false, "Code hit an error"],
    [step({ tool: "web_search" }), false, "Used web_search"],
  ])("%#: %o -> %s", (s, chart, title) => {
    expect(describeStep(s, chart).title).toBe(title);
  });

  it("names the tables a step saved for later questions", () => {
    const output =
      "Tables:\n- claims_clean: saved as df_claims_clean (2 rows, 3 columns) for later questions.\n" +
      "- totals: saved as df_totals_2 (4 rows, 2 columns) for later questions.\n- bad: not saved. Too large.";
    const saved = step({ output });

    expect(savedTablesOf(saved)).toEqual(["df_claims_clean", "df_totals_2"]);
    expect(describeStep(saved, false, savedTablesOf(saved)).title).toBe("Saved 2 tables");
    expect(describeStep(saved, false, ["df_x"]).title).toBe("Saved table df_x");
    expect(describeStep(saved, true, ["df_x"]).title).toBe("Built a chart");
    expect(savedTablesOf(step({ output: "Output:\nsaved as df_x (no)" }))).toEqual([]);
    expect(savedTablesOf(step({ output, status: "failed" }))).toEqual([]);
  });

  it("shows the duration once a step has finished", () => {
    expect(describeStep(step({ durationMs: 1234 })).detail).toBe("1.2 s");
    expect(describeStep(step({ durationMs: 1234, status: "running" })).detail).toBeNull();
  });

  it("formats durations", () => {
    expect(formatDuration(400)).toBe("0.4 s");
    expect(formatDuration(59_000)).toBe("59.0 s");
    expect(formatDuration(125_000)).toBe("2 min 5 s");
    expect(formatDuration(120_000)).toBe("2 min");
  });

  it("summarises a timeline", () => {
    expect(timelineSummary([], true)).toBe("Thinking");
    expect(timelineSummary([step({})], true)).toBe("Working");
    expect(timelineSummary([step({}), step({})], false, 3000)).toBe("Worked through 2 steps in 3.0 s");
    expect(timelineSummary([step({})], false)).toBe("Worked through 1 step");
  });
});

describe("charts per step", () => {
  it("uses the artifact's call when known", () => {
    expect(stepMadeChart(step({ callId: "c1" }), [{ id: "a", callId: "c1" }])).toBe(true);
    expect(stepMadeChart(step({ callId: "c2" }), [{ id: "a", callId: "c1" }])).toBe(false);
  });

  it("infers from the code for saved messages (no call link)", () => {
    const unlinked = [{ id: "a", callId: null }];
    expect(stepMadeChart(step({ args: { code: "show_chart(c)" } }), unlinked)).toBe(true);
    expect(stepMadeChart(step({ args: { code: "plt.plot(x)" } }), unlinked)).toBe(true);
    expect(stepMadeChart(step({ args: { code: "print(1)" } }), unlinked)).toBe(false);
    expect(stepMadeChart(step({ args: { code: "show_chart(c)" } }), [])).toBe(false);
    expect(stepMadeChart(step({ args: { code: "show_chart(c)" }, status: "failed" }), unlinked)).toBe(false);
  });
});

describe("saved messages", () => {
  const message: Message = {
    id: "m1",
    role: "assistant",
    content: "x",
    tool_calls: [
      { call_id: "c1", tool: "list_datasets", arguments: {}, output: "[]", is_error: false, duration_ms: 3 },
      { call_id: "c2", tool: "run_python", arguments: { code: "1/0" }, output: "Error", is_error: true, duration_ms: 9 },
    ],
    model: null,
    prompt_tokens: null,
    completion_tokens: null,
    latency_ms: null,
    cost_usd: null,
    error_message: null,
    artifact_ids: [],
    created_at: "2026-01-01T00:00:00Z",
  };

  it("turns tool calls into steps", () => {
    expect(stepsFromMessage(message).map((s) => [s.callId, s.status, s.durationMs])).toEqual([
      ["c1", "done", 3],
      ["c2", "failed", 9],
    ]);
  });

  it("is verified only when code ran successfully", () => {
    expect(isVerifiedMessage(message)).toBe(false);
    const ok = { ...message, tool_calls: [{ ...message.tool_calls![1]!, is_error: false }] };
    expect(isVerifiedMessage(ok)).toBe(true);
    expect(isVerifiedMessage({ ...message, tool_calls: null })).toBe(false);
  });
});
