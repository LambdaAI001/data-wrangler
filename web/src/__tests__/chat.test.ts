import { applyEvent } from "../pages/ChatPage";

const empty = { question: "q", steps: [], artifacts: [], error: null };

describe("applyEvent", () => {
  it("adds a step on tool_call and completes it on tool_result", () => {
    let turn = applyEvent(empty, {
      event: "tool_call",
      data: { call_id: "c1", tool: "run_python", arguments: { code: "1+1" } },
    });
    expect(turn.steps).toEqual([{ callId: "c1", tool: "run_python", args: { code: "1+1" }, done: false }]);
    turn = applyEvent(turn, { event: "tool_result", data: { call_id: "c1", output: "2", is_error: false } });
    expect(turn.steps[0]).toMatchObject({ output: "2", isError: false, done: true });
  });

  it("records artifacts and errors, and ignores unknown events", () => {
    let turn = applyEvent(empty, { event: "artifact", data: { artifact_id: "a1" } });
    turn = applyEvent(turn, { event: "error", data: { message: "Model unavailable" } });
    expect(turn.artifacts).toEqual(["a1"]);
    expect(turn.error).toBe("Model unavailable");
    expect(applyEvent(turn, { event: "heartbeat", data: {} })).toBe(turn);
  });

  it("does not mutate the previous turn", () => {
    const before = structuredClone(empty);
    applyEvent(empty, { event: "artifact", data: { artifact_id: "a1" } });
    expect(empty).toEqual(before);
  });
});
