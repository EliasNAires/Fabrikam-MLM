export const dynamic = "force-dynamic";

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await context.params;
  const backendUrl = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/+$/, "");
  const upstreamUrl = `${backendUrl}/api/positions/${encodeURIComponent(id)}/events`;

  const headers: Record<string, string> = {
    accept: "text/event-stream",
  };
  const cookie = request.headers.get("cookie");
  if (cookie) {
    headers.cookie = cookie;
  }

  let upstream: Response;
  try {
    upstream = await fetch(upstreamUrl, {
      headers,
      cache: "no-store",
      signal: request.signal,
    });
  } catch {
    if (request.signal.aborted) {
      return new Response(null, { status: 204 });
    }
    return Response.json(
      { detail: "Live updates temporarily unavailable." },
      { status: 503 },
    );
  }

  if (!upstream.ok) {
    const contentType = upstream.headers.get("content-type");
    return new Response(upstream.body, {
      status: upstream.status,
      headers: contentType ? { "Content-Type": contentType } : undefined,
    });
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    },
  });
}
