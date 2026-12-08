import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "./route";

describe("GET /api/positions/[id]/events SSE proxy", () => {
  const originalBackendUrl = process.env.BACKEND_URL;

  beforeEach(() => {
    process.env.BACKEND_URL = "http://backend.internal:8000";
  });

  afterEach(() => {
    process.env.BACKEND_URL = originalBackendUrl;
    vi.restoreAllMocks();
  });

  it("proxies the SSE stream with unbuffered headers and forwards cookies", async () => {
    const encoder = new TextEncoder();
    const upstreamBody = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode("event: status\ndata: {\"state\":\"processing\"}\n\n"));
        controller.close();
      },
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(upstreamBody, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const request = new Request("http://localhost:3000/api/positions/pos-123/events", {
      headers: { cookie: "fabrikam_session=abc" },
    });

    const response = await GET(request, { params: Promise.resolve({ id: "pos-123" }) });

    expect(fetchSpy).toHaveBeenCalledWith(
      "http://backend.internal:8000/api/positions/pos-123/events",
      expect.objectContaining({
        cache: "no-store",
        headers: expect.objectContaining({
          cookie: "fabrikam_session=abc",
          accept: "text/event-stream",
        }),
      }),
    );
    expect(response.status).toBe(200);
    expect(response.headers.get("Content-Type")).toBe("text/event-stream");
    expect(response.headers.get("Cache-Control")).toBe("no-cache, no-transform");
    expect(response.headers.get("X-Accel-Buffering")).toBe("no");
    expect(await response.text()).toContain('data: {"state":"processing"}');
  });

  it("propagates non-OK upstream status without forcing text/event-stream", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const request = new Request("http://localhost:3000/api/positions/pos-123/events");
    const response = await GET(request, { params: Promise.resolve({ id: "pos-123" }) });

    expect(response.status).toBe(401);
    expect(response.headers.get("Content-Type")).toBe("application/json");
    expect(response.headers.get("Cache-Control")).toBe("no-store");
  });

  it("returns 503 JSON when upstream fetch fails instead of throwing an unhandled 500", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));

    const request = new Request("http://localhost:3000/api/positions/pos-123/events", {
      headers: { cookie: "fabrikam_session=abc" },
    });
    const response = await GET(request, { params: Promise.resolve({ id: "pos-123" }) });

    expect(response.status).toBe(503);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(await response.json()).toEqual({
      detail: "Live updates temporarily unavailable.",
    });
  });

  it("handles client-aborted upstream fetches cleanly without throwing", async () => {
    const controller = new AbortController();
    controller.abort();
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new DOMException("Aborted", "AbortError"));

    const request = new Request("http://localhost:3000/api/positions/pos-123/events", {
      signal: controller.signal,
    });
    const response = await GET(request, { params: Promise.resolve({ id: "pos-123" }) });

    expect(response.status).toBe(204);
  });
});
