import type { NextRequest } from "next/server";
import {
  RANGE_HEADERS,
  backendPath,
  bodyRules,
  capStream,
  isMediaFile,
  upstreamError,
  type BodyRules,
} from "@/lib/bff";
import { backendFetch } from "@/lib/backend";
import { onVercel } from "@/lib/env";
import { isSameOrigin } from "@/lib/origin";
import { SESSION_COOKIE, isValidSessionToken } from "@/lib/session";

type Context = { params: Promise<{ path: string[] }> };
type Prepared = { init: RequestInit & { duplex?: "half" }; exceeded: () => boolean };

function reject(status: number, code: string, message: string): Response {
  return Response.json(
    { error: { code, message, details: [] } },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

const tooLarge = () => reject(413, "validation_failed", "body too large");
const never = () => false;

/** The upstream request's body: read whole (small JSON, an image) or streamed (a video). */
async function upstreamBody(request: NextRequest, rules: BodyRules): Promise<Prepared | Response> {
  if (request.method === "GET") return { init: {}, exceeded: never };
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > rules.maxBytes) return tooLarge();
  if (rules.stream) {
    if (!request.body) return { init: {}, exceeded: never };
    // Passed on as it arrives, never buffered here, and cut off past the limit. proxy.ts
    // leaves this path out of its matcher: Next buffers (and truncates at 10 MB) the body of
    // every request the proxy sees.
    const capped = capStream(request.body, rules.maxBytes);
    return {
      init: {
        headers: { "Content-Type": rules.contentType },
        body: capped.stream,
        duplex: "half",
      },
      exceeded: capped.exceeded,
    };
  }
  const body = await request.arrayBuffer();
  if (body.byteLength > rules.maxBytes) return tooLarge();
  // The Content-Type is chosen by path, never copied from the browser.
  return {
    init: body.byteLength ? { headers: { "Content-Type": rules.contentType }, body } : {},
    exceeded: never,
  };
}

async function handle(request: NextRequest, { params }: Context): Promise<Response> {
  if (!(await isValidSessionToken(request.cookies.get(SESSION_COOKIE)?.value))) {
    return reject(401, "unauthorized", "login required");
  }
  if (!isSameOrigin(request)) return reject(403, "forbidden", "cross-origin request refused");

  const target = backendPath((await params).path, request.nextUrl.search);
  if (!target) return reject(404, "not_found", "unknown route");

  const path = target.split("?")[0] ?? "";
  const rules = bodyRules(path);
  if (rules.stream && onVercel()) {
    // A Vercel function takes a few MB of body at most: a video cannot pass through it.
    return reject(413, "validation_failed", "video upload is not available on Vercel");
  }
  const prepared = await upstreamBody(request, rules);
  if (prepared instanceof Response) return prepared;

  // Only what the API needs. Cookies and the rest of the browser headers stay here.
  const headers = new Headers(prepared.init.headers);
  const range = request.headers.get("range");
  if (request.method === "GET" && range && isMediaFile(path)) headers.set("Range", range);

  try {
    const upstream = await backendFetch(
      target,
      { ...prepared.init, method: request.method, headers },
      rules.timeoutMs,
    );
    const out = new Headers({
      "Content-Type": upstream.headers.get("content-type") ?? "application/json",
      "Cache-Control": "no-store",
    });
    if (isMediaFile(path)) {
      for (const name of RANGE_HEADERS) {
        const value = upstream.headers.get(name);
        if (value) out.set(name, value);
      }
    }
    return new Response(upstream.body, { status: upstream.status, headers: out });
  } catch (error) {
    if (prepared.exceeded()) return tooLarge();
    console.error("bff upstream failed:", error instanceof Error ? error.name : "unknown error");
    return upstreamError();
  }
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
