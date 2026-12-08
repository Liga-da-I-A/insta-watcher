// Which backend paths the browser may reach through /api/bff. The browser is untrusted:
// it gets the admin API, minus the login throttle (which only this server may call).

const SEGMENT_FORBIDDEN = /[\\/\u0000-\u001f]/;
export const MAX_BODY_BYTES = 1024 * 1024;
// A scheduled post's image, already converted to JPEG by the browser.
export const UPLOAD_PATH = "/api/v1/schedule/media";
export const UPLOAD_MAX_BYTES = 8 * 1024 * 1024;
export const UPLOAD_CONTENT_TYPE = "image/jpeg";
// A reel's video, as the person picked it. Streamed to the API, never held in memory here.
// The API reads the real type from the file, so the browser's Content-Type is not trusted.
export const VIDEO_UPLOAD_PATH = "/api/v1/schedule/videos";
export const VIDEO_UPLOAD_MAX_BYTES = 300 * 1024 * 1024;
export const VIDEO_CONTENT_TYPE = "application/octet-stream";
// An uploaded file read back by the dashboard (a video is played and sought with Range).
const MEDIA_FILE_PATH = /^\/api\/v1\/schedule\/media\/\d+\/file$/;

export const DEFAULT_TIMEOUT_MS = 15_000;
// A 300 MB video takes minutes over a home connection, both ways.
export const MEDIA_TIMEOUT_MS = 30 * 60_000;

export type BodyRules = {
  maxBytes: number;
  contentType: string;
  /** Forward the body as a stream instead of reading it first. */
  stream: boolean;
  timeoutMs: number;
};

/** Body limit, Content-Type sent upstream and timeout for a backend path (no query string). */
export function bodyRules(path: string): BodyRules {
  if (path === UPLOAD_PATH) {
    return {
      maxBytes: UPLOAD_MAX_BYTES,
      contentType: UPLOAD_CONTENT_TYPE,
      stream: false,
      timeoutMs: DEFAULT_TIMEOUT_MS,
    };
  }
  if (path === VIDEO_UPLOAD_PATH) {
    return {
      maxBytes: VIDEO_UPLOAD_MAX_BYTES,
      contentType: VIDEO_CONTENT_TYPE,
      stream: true,
      timeoutMs: MEDIA_TIMEOUT_MS,
    };
  }
  return {
    maxBytes: MAX_BODY_BYTES,
    contentType: "application/json",
    stream: false,
    timeoutMs: isMediaFile(path) ? MEDIA_TIMEOUT_MS : DEFAULT_TIMEOUT_MS,
  };
}

/** A media file read: the only GET whose Range header goes upstream (video seeking). */
export function isMediaFile(path: string): boolean {
  return MEDIA_FILE_PATH.test(path);
}

/** Response headers of a media file worth passing to the browser, besides the type. */
export const RANGE_HEADERS = ["content-range", "accept-ranges", "content-length"] as const;

/**
 * Counts the bytes as they pass and errors the stream past `max`, so a body without (or with
 * a lying) Content-Length is cut off mid-way instead of being forwarded whole.
 */
export function capStream(
  body: ReadableStream<Uint8Array>,
  max: number,
): { stream: ReadableStream<Uint8Array>; exceeded: () => boolean } {
  let seen = 0;
  let over = false;
  const stream = body.pipeThrough(
    new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        seen += chunk.byteLength;
        if (seen > max) {
          over = true;
          controller.error(new Error("body too large"));
          return;
        }
        controller.enqueue(chunk);
      },
    }),
  );
  return { stream, exceeded: () => over };
}

/** Maps /api/bff/api/v1/x?y=1 to the backend path, or null if it must not be forwarded. */
export function backendPath(segments: string[], search: string): string | null {
  if (segments.length < 3 || segments[0] !== "api" || segments[1] !== "v1") return null;
  for (const segment of segments) {
    if (!segment || segment === "." || segment === ".." || SEGMENT_FORBIDDEN.test(segment)) {
      return null;
    }
  }
  if (segments[2] === "login-throttle") return null;
  return `/${segments.map(encodeURIComponent).join("/")}${search}`;
}

export function upstreamError(): Response {
  return Response.json(
    { error: { code: "upstream_error", message: "API unreachable", details: [] } },
    { status: 502, headers: { "Cache-Control": "no-store" } },
  );
}
