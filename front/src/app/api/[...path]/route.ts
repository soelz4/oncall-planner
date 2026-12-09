import type { NextRequest } from "next/server";


export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const API_PATHS = new Set(["auth/logout", "auth/session", "availability-notes", "calendar", "config", "export", "final-exports", "mattermost/send", "notifications", "notif", "notif/test", "profile", "reports/oncall", "requests", "requests/export", "requests/finalize", "requests/upload", "schedules", "schedules/insights", "schedules/suggest", "teams", "workbook"]);
const RESPONSE_HEADERS = [
  "cache-control",
  "content-disposition",
  "content-type",
  "expires",
  "pragma",
];
const TRANSIENT_CONNECTION_ERRORS = new Set(["ECONNRESET", "ECONNREFUSED", "EPIPE", "EAI_AGAIN", "UND_ERR_SOCKET"]);

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

async function proxy(request: NextRequest, context: RouteContext): Promise<Response> {
  const { path } = await context.params;
  const apiPath = path.join("/");
  if (!API_PATHS.has(apiPath) && !/^(?:availability-notes\/\d+|final-exports\/\d+(?:\/(?:xlsx|pdf))?|teams\/[^/]+\/(?:members|draft|template|report)|requests\/\d+(?:\/(?:review|export|events))?|schedules\/\d+(?:\/export)?)$/.test(apiPath)) {
    return Response.json({ detail: "مسیر API پیدا نشد." }, { status: 404 });
  }

  const backend = (process.env.BACKEND_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
  const target = new URL(`${backend}/api/${apiPath}`);
  target.search = request.nextUrl.search;

  const headers = new Headers();
  for (const name of ["accept", "accept-language", "content-type", "cookie", "origin", "referer", "x-csrftoken"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const host = request.headers.get("host");
  if (host) headers.set("X-Forwarded-Host", host);

  const readOnly = request.method === "GET" || request.method === "HEAD";
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(60_000)]);
  try {
    const options: RequestInit = {
      method: request.method,
      headers,
      body: readOnly ? undefined : await request.arrayBuffer(),
      cache: "no-store",
      signal,
    };
    let upstream: Response;
    try {
      upstream = await fetch(target, options);
    } catch (error) {
      const cause = error instanceof TypeError ? error.cause : null;
      const code = cause && typeof cause === "object" && "code" in cause ? String(cause.code) : "";
      if (!readOnly || signal.aborted || !TRANSIENT_CONNECTION_ERRORS.has(code)) throw error;
      upstream = await fetch(target, options);
    }
    const responseHeaders = new Headers();
    for (const name of RESPONSE_HEADERS) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) responseHeaders.append("set-cookie", cookie);
    if (!responseHeaders.has("cache-control")) responseHeaders.set("cache-control", "no-store");
    return new Response(upstream.body, {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch (error) {
    if (request.signal.aborted) return new Response(null, { status: 499, headers: { "Cache-Control": "no-store" } });
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    console.error(`[api-proxy] ${request.method} /api/${apiPath} failed:`, error);
    return Response.json(
      { detail: timedOut ? "زمان پاسخ‌گویی سرویس بک‌اند بیش از حد مجاز بود." : "ارتباط با سرویس بک‌اند برقرار نشد." },
      { status: timedOut ? 504 : 502, headers: { "Cache-Control": "no-store" } },
    );
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const DELETE = proxy;
