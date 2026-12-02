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
