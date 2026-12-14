import { type NextRequest, NextResponse } from "next/server";

export const dynamic = "force-dynamic";

const SERVICE_TARGETS: Record<string, string> = {
  t1: process.env["INTERNAL_TASK1_URL"] ?? "http://127.0.0.1:8001",
  t2: process.env["INTERNAL_TASK2_URL"] ?? "http://127.0.0.1:8002",
  t3: process.env["INTERNAL_TASK3_URL"] ?? "http://127.0.0.1:8003",
};

async function forward(
  req: NextRequest,
  context: { params: Promise<{ service: string; path: string[] }> }
) {
  const { service, path } = await context.params;
  const base = SERVICE_TARGETS[service];
  if (!base) {
    return NextResponse.json({ error: `Unknown service: ${service}` }, { status: 404 });
  }

  const targetUrl = `${base.replace(/\/+$/, "")}/${path.join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const tenant = req.headers.get("x-tenant-id");
  if (tenant) headers.set("x-tenant-id", tenant);
  const reqId = req.headers.get("x-request-id");
  if (reqId) headers.set("x-request-id", reqId);

  const init: RequestInit = {
    method: req.method,
    headers,
    signal: AbortSignal.timeout(180000),
  };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = await req.arrayBuffer();
  }

  try {
    const upstream = await fetch(targetUrl, init);
    const body = await upstream.arrayBuffer();
    const outHeaders = new Headers();
    const upType = upstream.headers.get("content-type");
    if (upType) outHeaders.set("content-type", upType);
    return new NextResponse(body, { status: upstream.status, headers: outHeaders });
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Upstream service unreachable";
    return NextResponse.json({ error: msg }, { status: 502 });
  }
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
