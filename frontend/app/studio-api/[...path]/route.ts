import type { NextRequest } from "next/server";

/**
 * 独立原型（public/studio.html）的 API 通道。
 *
 * 原型与 Next 同源，但 Next 的 `/api` rewrite 会缓冲 SSE；这里用 Route Handler
 * 直接转发并流式返回 upstream body，避免跨域与缓冲，同时不改后端的 CORS。
 */
export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const API_ORIGIN = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const incoming = new URL(request.url);
  const target = `${API_ORIGIN}/${path.join("/")}${incoming.search}`;

  const headers = new Headers();
  for (const key of ["content-type", "accept", "last-event-id"]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }

  const init: RequestInit = {
    method: request.method,
    headers,
    cache: "no-store",
    redirect: "manual",
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = await request.arrayBuffer();
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch (error) {
    // 把“连不上后端”变成可诊断的 502，而不是让浏览器抛一个无上下文的 TypeError。
    // API_ORIGIN 不是秘密，直接回显，省得用户去翻 next.config / 环境变量。
    return Response.json(
      {
        error: {
          code: "UPSTREAM_UNREACHABLE",
          message: `后端不可达：${API_ORIGIN}`,
          details: {
            api_origin: API_ORIGIN,
            target,
            cause: error instanceof Error ? error.message : String(error),
          },
        },
      },
      { status: 502 },
    );
  }
  const out = new Headers();
  for (const key of ["content-type", "cache-control"]) {
    const value = upstream.headers.get(key);
    if (value) out.set(key, value);
  }
  out.set("X-Accel-Buffering", "no");
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export {
  forward as GET,
  forward as POST,
  forward as PUT,
  forward as PATCH,
  forward as DELETE,
  forward as HEAD,
  forward as OPTIONS,
};
