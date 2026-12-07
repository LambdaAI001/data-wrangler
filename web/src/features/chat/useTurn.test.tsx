import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import { apiFetch } from "@/api/client";
import { readEvents, type StreamEvent } from "@/api/sse";

import { STOPPED_MESSAGE } from "./turn";
import { useTurn } from "./useTurn";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  ApiError: class ApiError extends Error {
    status = 0;
  },
}));
vi.mock("@/api/sse", () => ({ readEvents: vi.fn() }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { error: vi.fn(), promise: vi.fn() }) }));

const STOP_URL = "/api/v1/conversations/c1/messages/u1/stop";

/** A stream the test drives: push events, then end it. */
function controlledStream() {
  let push: (event: StreamEvent) => void = () => undefined;
  let end: () => void = () => undefined;
  let signal: AbortSignal | undefined;
  vi.mocked(readEvents).mockImplementation((_response, onEvent, abort) => {
    push = onEvent;
    signal = abort;
    return new Promise<void>((resolve) => {
      end = resolve;
      abort?.addEventListener("abort", () => resolve());
    });
  });
  return {
    push: (event: string, data: Record<string, unknown> = {}) => act(() => push({ event, data })),
    end: () => act(async () => end()),
    aborted: () => signal?.aborted ?? false,
  };
}

function renderTurn() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(() => useTurn("c1"), { wrapper });
}

function stopCalls() {
  return vi.mocked(apiFetch).mock.calls.filter(([url]) => url === STOP_URL);
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset();
  vi.mocked(apiFetch).mockResolvedValue(new Response(null, { status: 202 }));
});

describe("useTurn stop", () => {
  it("asks the server to stop and keeps reading until it confirms", async () => {
    const stream = controlledStream();
    const { result } = renderTurn();
    act(() => void result.current.send("A long analysis?"));
    await waitFor(() => expect(readEvents).toHaveBeenCalled());
    await stream.push("message_start", { user_message_id: "u1" });

    act(() => result.current.stop());

    expect(stopCalls()).toHaveLength(1);
    expect(stopCalls()[0]?.[1]).toMatchObject({ method: "POST" });
    expect(result.current.stopping).toBe(true);
    expect(stream.aborted()).toBe(false); // still listening for the confirmation

    await stream.push("error", { code: "stopped", message: STOPPED_MESSAGE });
    await stream.push("done");
    await stream.end();
    await waitFor(() => expect(result.current.live).toBeNull());
    expect(result.current.stopping).toBe(false);
    expect(result.current.awaitingSince).toBeNull(); // nothing left to wait for
  });

  it("sends the stop once the server names the turn", async () => {
    const stream = controlledStream();
    const { result } = renderTurn();
    act(() => void result.current.send("Quick?"));
    await waitFor(() => expect(readEvents).toHaveBeenCalled());

    act(() => result.current.stop());
    expect(stopCalls()).toHaveLength(0);

    await stream.push("message_start", { user_message_id: "u1" });
    expect(stopCalls()).toHaveLength(1);
    act(() => result.current.stop()); // pressing again sends nothing more
    expect(stopCalls()).toHaveLength(1);
  });

  it("falls back to stop watching when the stop request fails", async () => {
    const stream = controlledStream();
    const { result } = renderTurn();
    act(() => void result.current.send("A long analysis?"));
    await waitFor(() => expect(readEvents).toHaveBeenCalled());
    await stream.push("message_start", { user_message_id: "u1" });
    vi.mocked(apiFetch).mockImplementation(async (url) => {
      if (url === STOP_URL) throw new Error("offline");
      return new Response(null, { status: 202 });
    });

    await act(async () => result.current.stop());

    await waitFor(() => expect(stream.aborted()).toBe(true));
  });
});
