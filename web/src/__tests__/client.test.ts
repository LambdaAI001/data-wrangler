import { api, ApiError, configureClient } from "../api/client";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  configureClient({ getToken: async () => "tok", getWorkspaceId: () => "ws-1" });
});

afterEach(() => vi.unstubAllGlobals());

function lastHeaders(): Headers {
  const init = fetchMock.mock.calls.at(-1)?.[1];
  return new Headers(init?.headers);
}

describe("api client", () => {
  it("sends the bearer token, workspace and JSON content type", async () => {
    fetchMock.mockResolvedValue(Response.json({ ok: true }));
    await expect(api("/api/v1/datasets", { method: "POST", body: "{}" })).resolves.toEqual({ ok: true });
    const headers = lastHeaders();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/datasets");
    expect(headers.get("Authorization")).toBe("Bearer tok");
    expect(headers.get("X-Workspace-ID")).toBe("ws-1");
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("does not send a workspace to /me, or a JSON type with form data", async () => {
    fetchMock.mockImplementation(async () => Response.json({}));
    await api("/api/v1/me");
    expect(lastHeaders().get("X-Workspace-ID")).toBeNull();
    await api("/api/v1/datasets", { method: "POST", body: new FormData() });
    expect(lastHeaders().get("Content-Type")).toBeNull();
  });

  it("returns undefined for 204", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    await expect(api("/api/v1/datasets/x", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("turns the error envelope into an ApiError", async () => {
    fetchMock.mockResolvedValue(
      Response.json(
        { error: { code: "budget_exceeded", message: "Over budget", details: { used: 5 }, request_id: "r1" } },
        { status: 429 },
      ),
    );
    const error = await api("/api/v1/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 429, code: "budget_exceeded", message: "Over budget", requestId: "r1" });
    expect((error as ApiError).details).toEqual({ used: 5 });
  });

  it("copes with a non-JSON error body", async () => {
    fetchMock.mockResolvedValue(new Response("<html>bad gateway</html>", { status: 502, statusText: "Bad Gateway" }));
    await expect(api("/api/v1/x")).rejects.toMatchObject({ status: 502, code: "error", message: "Bad Gateway" });
  });
});

/** Minimal XMLHttpRequest stand-in: records the request, then plays back a scripted reply. */
class FakeXhr {
  static last: FakeXhr | null = null;
  static reply: { status: number; body: string; progress?: [number, number][] } = { status: 202, body: "{}" };
  method = "";
  url = "";
  headers: Record<string, string> = {};
  status = 0;
  statusText = "";
  responseText = "";
  upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string) {
    this.method = method;
    this.url = url;
    FakeXhr.last = this;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send() {
    queueMicrotask(() => {
      for (const [loaded, total] of FakeXhr.reply.progress ?? []) {
        this.upload.onprogress?.({ lengthComputable: true, loaded, total });
      }
      this.status = FakeXhr.reply.status;
      this.responseText = FakeXhr.reply.body;
      this.onload?.();
    });
  }
  abort() {
    this.onabort?.();
  }
}

describe("uploadDataset", () => {
  beforeEach(() => vi.stubGlobal("XMLHttpRequest", FakeXhr));

  it("posts the file with the token and workspace, reporting progress", async () => {
    const { uploadDataset } = await import("../features/datasets/upload");
    FakeXhr.reply = { status: 202, body: '{"upload_group_id":"g1"}', progress: [[50, 100], [100, 100]] };
    const progress: number[] = [];
    const result = await uploadDataset(new File(["a,b\n1,2"], "x.csv"), {
      workspaceId: "ws-9",
      getToken: async () => "tok",
      onProgress: (f) => progress.push(f),
    });
    expect(result).toEqual({ upload_group_id: "g1" });
    expect(FakeXhr.last).toMatchObject({ method: "POST", url: "http://localhost:8000/api/v1/datasets" });
    expect(FakeXhr.last?.headers).toEqual({ Authorization: "Bearer tok", "X-Workspace-ID": "ws-9" });
    expect(progress).toEqual([0.5, 1, 1]);
  });

  it("turns the error envelope into an ApiError", async () => {
    const { uploadDataset } = await import("../features/datasets/upload");
    FakeXhr.reply = {
      status: 413,
      body: JSON.stringify({ error: { code: "too_large", message: "File too large", request_id: "r9" } }),
    };
    const error = await uploadDataset(new File(["x"], "x.csv"), { workspaceId: "w", getToken: async () => null }).catch(
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 413, code: "too_large", message: "File too large", requestId: "r9" });
    expect(FakeXhr.last?.headers.Authorization).toBeUndefined();
  });
});
