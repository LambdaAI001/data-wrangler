import { readEvents, SseParser } from "../api/sse";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder();
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

describe("SseParser", () => {
  it("parses complete events and keeps partial ones buffered", () => {
    const parser = new SseParser();
    expect(parser.push('event: tool_call\ndata: {"tool": "run_python"}\n\nevent: do')).toEqual([
      { event: "tool_call", data: { tool: "run_python" } },
    ]);
    expect(parser.push('ne\ndata: {"message_id": "m1"}\n\n')).toEqual([
      { event: "done", data: { message_id: "m1" } },
    ]);
  });

  it("parses the streaming answer events", () => {
    const parser = new SseParser();
    expect(
      parser.push('event: answer_delta\ndata: {"text": "Hello "}\n\nevent: answer_reset\ndata: {}\n\n'),
    ).toEqual([
      { event: "answer_delta", data: { text: "Hello " } },
      { event: "answer_reset", data: {} },
    ]);
  });

  it("handles CRLF, keep-alive comments and multi-line data", () => {
    const parser = new SseParser();
    const events = parser.push(': ping\r\n\r\ndata: {"a":\r\ndata: 1}\r\n\r\n');
    expect(events).toEqual([{ event: "message", data: { a: 1 } }]);
  });

  it("skips events whose data is not a JSON object", () => {
    expect(new SseParser().push("event: x\ndata: not json\n\nevent: y\ndata: [1]\n\n")).toEqual([]);
  });

  it("flushes a final event that has no trailing blank line", () => {
    const parser = new SseParser();
    expect(parser.push('event: done\ndata: {}')).toEqual([]);
    expect(parser.flush()).toEqual([{ event: "done", data: {} }]);
    expect(parser.flush()).toEqual([]);
  });
});

describe("readEvents", () => {
  it("emits events split across network chunks", async () => {
    const seen: unknown[] = [];
    await readEvents(
      new Response(streamOf(['event: artifact\ndata: {"artifact', '_id": "a1"}\n', "\n"])),
      (e) => seen.push(e),
    );
    expect(seen).toEqual([{ event: "artifact", data: { artifact_id: "a1" } }]);
  });

  it("emits a final unterminated event at end of stream", async () => {
    const seen: unknown[] = [];
    await readEvents(new Response(streamOf(['event: done\ndata: {}'])), (e) => seen.push(e));
    expect(seen).toEqual([{ event: "done", data: {} }]);
  });

  it("stops quietly when aborted (the turn keeps running server-side)", async () => {
    const encoder = new TextEncoder();
    let push: ((text: string) => void) | null = null;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        push = (text) => controller.enqueue(encoder.encode(text));
      },
    });
    const controller = new AbortController();
    const seen: string[] = [];
    const done = readEvents(
      new Response(body),
      (e) => {
        seen.push(e.event);
        controller.abort();
      },
      controller.signal,
    );
    push!('event: answer_delta\ndata: {"text": "a"}\n\n');
    await expect(done).resolves.toBeUndefined();
    expect(seen).toEqual(["answer_delta"]);
  });

  it("does nothing when already aborted", async () => {
    const controller = new AbortController();
    controller.abort();
    const onEvent = vi.fn();
    await readEvents(new Response(streamOf(["event: done\ndata: {}\n\n"])), onEvent, controller.signal);
    expect(onEvent).not.toHaveBeenCalled();
  });
});
