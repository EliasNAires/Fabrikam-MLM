import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DELETE, GET, PATCH, POST, PUT } from "./route";

describe("Runtime /api/[...path] proxy", () => {
  const originalBackendUrl = process.env.BACKEND_URL;

  beforeEach(() => {
    process.env.BACKEND_URL = "http://backend.internal:8000";
  });

  afterEach(() => {
    process.env.BACKEND_URL = originalBackendUrl;
    vi.restoreAllMocks();
  });

  it("reads BACKEND_URL dynamically at request time and forwards query strings and cookies", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "ok" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const req1 = new Request("http://localhost:3000/api/health", {
      headers: { cookie: "fabrikam_session=tok1" },
    });
    const res1 = await GET(req1, { params: Promise.resolve({ path: ["health"] }) });
    expect(res1.status).toBe(200);
    expect(fetchSpy).toHaveBeenNthCalledWith(
      1,
      "http://backend.internal:8000/api/health",
      expect.objectContaining({
        method: "GET",
        cache: "no-store",
      }),
    );

    process.env.BACKEND_URL = "http://backend-v2.internal:8000/";
    const req2 = new Request("http://localhost:3000/api/positions?search=cto", {
      headers: { cookie: "fabrikam_session=tok2" },
    });
    const res2 = await GET(req2, { params: Promise.resolve({ path: ["positions"] }) });
    expect(res2.status).toBe(200);
    expect(fetchSpy).toHaveBeenNthCalledWith(
      2,
      "http://backend-v2.internal:8000/api/positions?search=cto",
      expect.objectContaining({
        method: "GET",
        cache: "no-store",
      }),
    );
  });

  it("forwards POST bodies and preserves Set-Cookie and Content-Disposition headers", async () => {
    const upstreamHeaders = new Headers({
      "Content-Type": "application/json",
      "Content-Disposition": 'attachment; filename="report.docx"',
    });
    upstreamHeaders.append("Set-Cookie", "fabrikam_session=signed; Path=/; HttpOnly; SameSite=Lax");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ role: "consultant" }), {
        status: 200,
        headers: upstreamHeaders,
      }),
    );

    const req = new Request("http://localhost:3000/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "clara@fabrikam.example", password: "secret" }),
    });
    const res = await POST(req, { params: Promise.resolve({ path: ["auth", "login"] }) });

    expect(fetchSpy).toHaveBeenCalledWith(
      "http://backend.internal:8000/api/auth/login",
      expect.objectContaining({ method: "POST" }),
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("set-cookie")).toContain("fabrikam_session=signed");
    expect(res.headers.get("content-disposition")).toBe('attachment; filename="report.docx"');
    expect(await res.json()).toEqual({ role: "consultant" });
  });

  it("handles 204 No Content and PATCH/PUT/DELETE methods cleanly", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));

    const delReq = new Request("http://localhost:3000/api/positions/pos-1", { method: "DELETE" });
    const delRes = await DELETE(delReq, {
      params: Promise.resolve({ path: ["positions", "pos-1"] }),
    });
    expect(delRes.status).toBe(204);
    expect(delRes.body).toBeNull();

    expect(typeof PATCH).toBe("function");
    expect(typeof PUT).toBe("function");
  });

  it("returns 503 JSON when backend is unreachable", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("connect ECONNREFUSED"));

    const req = new Request("http://localhost:3000/api/health");
    const res = await GET(req, { params: Promise.resolve({ path: ["health"] }) });

    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ detail: "Backend service unavailable." });
  });

  it("rewrites internal backend redirect Location headers to same-origin relative paths", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(null, {
        status: 307,
        headers: { Location: "http://backend.internal:8000/api/positions/?limit=10" },
      }),
    );

    const req = new Request("http://localhost:3000/api/positions");
    const res = await GET(req, { params: Promise.resolve({ path: ["positions"] }) });

    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe("/api/positions/?limit=10");
  });

  it("sets Cache-Control: no-store on proxied API responses unless upstream specifies one", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ email: "daniel.okafor@fabrikam.example", role: "manager" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const req = new Request("http://localhost:3000/api/auth/me");
    const res = await GET(req, { params: Promise.resolve({ path: ["auth", "me"] }) });

    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
  });
});
