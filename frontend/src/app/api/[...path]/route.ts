export const dynamic = "force-dynamic";

const REQUEST_HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "content-length",
  "host",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

const RESPONSE_HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "set-cookie",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

const BODY_FORBIDDEN_STATUSES = new Set([101, 204, 205, 304]);

type RouteContext = { params: Promise<{ path: string[] }> };

async function proxyToBackend(request: Request, context: RouteContext): Promise<Response> {
  const { path } = await context.params;
  const backendUrl = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/+$/, "");
  const incomingUrl = new URL(request.url);
  const encodedPath = path.map((segment) => encodeURIComponent(segment)).join("/");
  const upstreamUrl = `${backendUrl}/api/${encodedPath}${incomingUrl.search}`;

  const forwardHeaders = new Headers();
  request.headers.forEach((value, key) => {
    if (!REQUEST_HOP_BY_HOP_HEADERS.has(key.toLowerCase())) {
      forwardHeaders.append(key, value);
    }
  });

  const method = request.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD" && request.body !== null;

  const init: RequestInit & { duplex?: "half" } = {
    method,
    headers: forwardHeaders,
    cache: "no-store",
    redirect: "manual",
    signal: request.signal,
  };
  if (hasBody) {
    init.body = request.body;
    init.duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(upstreamUrl, init);
  } catch {
    if (request.signal.aborted) {
      return new Response(null, { status: 204 });
    }
    return Response.json(
      { detail: "Backend service unavailable." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (RESPONSE_HOP_BY_HOP_HEADERS.has(lower)) {
      return;
    }
    if (lower === "location" && value.startsWith(backendUrl)) {
      const relativeLocation = value.slice(backendUrl.length) || "/";
      responseHeaders.append(key, relativeLocation);
      return;
    }
    responseHeaders.append(key, value);
  });

  const getSetCookie = (upstream.headers as Headers & { getSetCookie?: () => string[] })
    .getSetCookie;
  if (typeof getSetCookie === "function") {
    for (const cookie of getSetCookie.call(upstream.headers)) {
      responseHeaders.append("set-cookie", cookie);
    }
  } else {
    const singleCookie = upstream.headers.get("set-cookie");
    if (singleCookie) {
      responseHeaders.append("set-cookie", singleCookie);
    }
  }

  if (!responseHeaders.has("cache-control")) {
    responseHeaders.set("cache-control", "no-store");
  }

  const body = BODY_FORBIDDEN_STATUSES.has(upstream.status) ? null : upstream.body;
  return new Response(body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export const GET = proxyToBackend;
export const POST = proxyToBackend;
export const PUT = proxyToBackend;
export const PATCH = proxyToBackend;
export const DELETE = proxyToBackend;
export const HEAD = proxyToBackend;
export const OPTIONS = proxyToBackend;
