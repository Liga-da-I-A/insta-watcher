import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET, POST } from "@/app/api/bff/[...path]/route";
import {
  MAX_BODY_BYTES,
  MEDIA_TIMEOUT_MS,
  UPLOAD_MAX_BYTES,
  VIDEO_UPLOAD_MAX_BYTES,
  bodyRules,
  capStream,
} from "@/lib/bff";
import { SESSION_COOKIE, createSessionToken } from "@/lib/session";
import { API_TOKEN, setupTestEnv } from "./setup";

setupTestEnv();

const HOST = "app.example.test";
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => Response.json({ upstream: true }));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function call(
  handler: typeof GET,
  path: string,
  options: { method?: string; headers?: Record<string, string>; body?: BodyInit; session?: boolean } = {},
) {
  const headers = new Headers({ host: HOST, ...options.headers });
  if (options.session !== false) {
    headers.set("cookie", `${SESSION_COOKIE}=${await createSessionToken()}`);
  }
  const request = new NextRequest(`https://${HOST}/api/bff/${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body,
  });
  return handler(request, { params: Promise.resolve({ path: path.split("?")[0]!.split("/") }) });
}

const sameOrigin = { origin: `https://${HOST}`, "content-type": "application/json" };

describe("BFF route", () => {
  it("refuses a request without a session and never reaches the backend", async () => {
    const response = await call(GET, "api/v1/campaigns", { session: false });
    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a forged session cookie", async () => {
    const response = await call(GET, "api/v1/campaigns", {
      session: false,
      headers: { cookie: `${SESSION_COOKIE}=not.a.jwt` },
    });
    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a cross-site write", async () => {
    const response = await call(POST, "api/v1/campaigns", {
      method: "POST",
      headers: { origin: "https://evil.test", "content-type": "application/json" },
      body: "{}",
    });
    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not expose the login throttle or non-admin paths", async () => {
    for (const path of ["api/v1/login-throttle/failure", "webhook", "api/v1/../../webhook"]) {
      const response = await call(POST, path, { method: "POST", headers: sameOrigin, body: "{}" });
      expect(response.status).toBe(404);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards a read with the admin token and the query string", async () => {
    const response = await call(GET, "api/v1/deliveries?status=FAILED");
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ upstream: true });
    expect(response.headers.get("cache-control")).toBe("no-store");

    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("https://api.example.test/api/v1/deliveries?status=FAILED");
    expect(new Headers(init.headers).get("authorization")).toBe(`Bearer ${API_TOKEN}`);
    expect(init.redirect).toBe("manual");
  });

  it("forwards a write's JSON body but nothing else from the browser", async () => {
    await call(POST, "api/v1/campaigns", {
      method: "POST",
      headers: { ...sameOrigin, authorization: "Bearer attacker", "x-forwarded-for": "1.2.3.4" },
      body: JSON.stringify({ name: "x" }),
    });
    const [, init] = fetchMock.mock.calls[0]!;
    const sent = new Headers(init.headers);
    expect(sent.get("authorization")).toBe(`Bearer ${API_TOKEN}`);
    expect(sent.get("content-type")).toBe("application/json");
    expect(sent.get("cookie")).toBeNull();
    expect(sent.get("x-forwarded-for")).toBeNull();
    expect(Buffer.from(init.body).toString()).toBe('{"name":"x"}');
  });

  it("passes the backend's error status and body through", async () => {
    fetchMock.mockResolvedValueOnce(
      Response.json({ error: { code: "validation_failed" } }, { status: 422 }),
    );
    const response = await call(POST, "api/v1/campaigns", {
      method: "POST",
      headers: sameOrigin,
      body: "{}",
    });
    expect(response.status).toBe(422);
    expect((await response.json()).error.code).toBe("validation_failed");
  });

  it("rejects an oversized body", async () => {
    const response = await call(POST, "api/v1/campaigns", {
      method: "POST",
      headers: sameOrigin,
      body: "x".repeat(MAX_BODY_BYTES + 1),
    });
    expect(response.status).toBe(413);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("answers 502 without leaking the token when the backend is down", async () => {
    fetchMock.mockRejectedValueOnce(new Error(`connect failed, sent Bearer ${API_TOKEN}`));
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const response = await call(GET, "api/v1/status");
    expect(response.status).toBe(502);
    expect(await response.text()).not.toContain(API_TOKEN);
  });

  it("lets only the image upload through above 1 MB, sent upstream as JPEG", async () => {
    const big = new Uint8Array(MAX_BODY_BYTES + 10);
    const upload = await call(POST, "api/v1/schedule/media", {
      method: "POST",
      headers: { origin: `https://${HOST}`, "content-type": "text/html" },
      body: big,
    });
    expect(upload.status).toBe(200);
    const init = fetchMock.mock.calls[0]![1] as RequestInit;
    expect(new Headers(init.headers).get("content-type")).toBe("image/jpeg");

    const other = await call(POST, "api/v1/campaigns", {
      method: "POST",
      headers: sameOrigin,
      body: big,
    });
    expect(other.status).toBe(413);

    const huge = await call(POST, "api/v1/schedule/media", {
      method: "POST",
      headers: { origin: `https://${HOST}`, "content-type": "image/jpeg" },
      body: new Uint8Array(UPLOAD_MAX_BYTES + 1),
    });
    expect(huge.status).toBe(413);
  });

  describe("video upload", () => {
    const videoHeaders = { origin: `https://${HOST}`, "content-type": "video/quicktime" };

    it("streams the body upstream instead of reading it first", async () => {
      let received = 0;
      fetchMock.mockImplementationOnce(async (_url: string, init: RequestInit) => {
        // A stream, not a buffer: the route never held the whole file.
        expect(init.body).toBeInstanceOf(ReadableStream);
        const reader = (init.body as ReadableStream<Uint8Array>).getReader();
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          received += value.byteLength;
        }
        return Response.json({ id: 7, kind: "VIDEO" }, { status: 201 });
      });
      const response = await call(POST, "api/v1/schedule/videos", {
        method: "POST",
        headers: videoHeaders,
        body: new Uint8Array(3 * 1024 * 1024),
      });
      expect(response.status).toBe(201);
      expect(received).toBe(3 * 1024 * 1024);
      const init = fetchMock.mock.calls[0]![1] as RequestInit & { duplex?: string };
      expect(init.duplex).toBe("half");
      // The browser's type is not trusted: the API reads the container itself.
      expect(new Headers(init.headers).get("content-type")).toBe("application/octet-stream");
      expect(bodyRules("/api/v1/schedule/videos").timeoutMs).toBe(MEDIA_TIMEOUT_MS);
    });

    it("refuses a declared size over 300 MB before reaching the backend", async () => {
      const response = await call(POST, "api/v1/schedule/videos", {
        method: "POST",
        headers: { ...videoHeaders, "content-length": String(VIDEO_UPLOAD_MAX_BYTES + 1) },
        body: new Uint8Array(10),
      });
      expect(response.status).toBe(413);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it("is refused on Vercel, where a function cannot take the body", async () => {
      process.env.VERCEL = "1";
      try {
        const response = await call(POST, "api/v1/schedule/videos", {
          method: "POST",
          headers: videoHeaders,
          body: new Uint8Array(10),
        });
        expect(response.status).toBe(413);
        expect((await response.json()).error.message).toContain("Vercel");
        expect(fetchMock).not.toHaveBeenCalled();
      } finally {
        delete process.env.VERCEL;
      }
    });
  });

  it("forwards Range only for media files, and passes the partial answer back", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(new Uint8Array(100), {
        status: 206,
        headers: {
          "content-type": "video/mp4",
          "content-range": "bytes 0-99/5000",
          "accept-ranges": "bytes",
          "content-length": "100",
        },
      }),
    );
    const media = await call(GET, "api/v1/schedule/media/3/file", {
      headers: { range: "bytes=0-99" },
    });
    expect(media.status).toBe(206);
    expect(media.headers.get("content-range")).toBe("bytes 0-99/5000");
    expect(media.headers.get("content-type")).toBe("video/mp4");
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).get("range")).toBe("bytes=0-99");

    await call(GET, "api/v1/campaigns", { headers: { range: "bytes=0-99" } });
    expect(new Headers(fetchMock.mock.calls[1]![1].headers).get("range")).toBeNull();
  });
});

describe("capStream", () => {
  function source(chunks: number, size: number, pulled: number[]) {
    let i = 0;
    return new ReadableStream<Uint8Array>({
      pull(controller) {
        if (i === chunks) return controller.close();
        pulled.push(i++);
        controller.enqueue(new Uint8Array(size));
      },
    });
  }

  it("passes a body under the limit untouched", async () => {
    const { stream, exceeded } = capStream(source(4, 100, []), 400);
    expect((await new Response(stream).arrayBuffer()).byteLength).toBe(400);
    expect(exceeded()).toBe(false);
  });

  it("errors the stream as soon as it passes the limit", async () => {
    const pulled: number[] = [];
    const { stream, exceeded } = capStream(source(1000, 100, pulled), 250);
    await expect(new Response(stream).arrayBuffer()).rejects.toThrow();
    expect(exceeded()).toBe(true);
    expect(pulled.length).toBeLessThan(10); // stopped near the limit, not after 1000 chunks
  });
});
