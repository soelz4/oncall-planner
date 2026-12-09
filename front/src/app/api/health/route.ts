export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(): Promise<Response> {
  const backend = (process.env.BACKEND_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
  try {
    let response = await fetch(`${backend}/readyz`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3_000),
    });
    // Keep rolling deployments healthy while an older backend still exposes only /healthz.
    if (response.status === 404) {
      response = await fetch(`${backend}/healthz`, {
        cache: "no-store",
        signal: AbortSignal.timeout(3_000),
      });
    }
    if (!response.ok) throw new Error(`backend readiness returned ${response.status}`);
    return Response.json({ status: "ready" }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    console.error("[health] backend readiness failed:", error);
    return Response.json(
      { status: "unavailable" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
