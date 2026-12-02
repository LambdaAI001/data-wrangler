import { readEvents, SseParser } from "../api/sse";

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

  it("handles CRLF, keep-alive comments and multi-line data", () => {
    const parser = new SseParser();
    const events = parser.push(': ping\r\n\r\ndata: {"a":\r\ndata: 1}\r\n\r\n');
    expect(events).toEqual([{ event: "message", data: { a: 1 } }]);
  });

  it("skips events whose data is not JSON", () => {
    expect(new SseParser().push("event: x\ndata: not json\n\n")).toEqual([]);
  });
});

describe("readEvents", () => {
  it("emits events split across network chunks", async () => {
    const chunks = ['event: artifact\ndata: {"artifact', '_id": "a1"}\n', "\n"];
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        const encoder = new TextEncoder();
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    });
    const seen: unknown[] = [];
    await readEvents(new Response(stream), (e) => seen.push(e));
    expect(seen).toEqual([{ event: "artifact", data: { artifact_id: "a1" } }]);
  });
});
