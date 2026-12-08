// A reel's video goes up as it is: no conversion in the browser. Before sending, a <video>
// element reads its duration and size (no decoding beyond the metadata) so the obvious
// problems show up at once instead of after a 300 MB upload. The API checks the file again.
import { ApiCallError, parseApiError } from "@/lib/api-error";
import { messages } from "@/lib/messages";
import type { Media, VideoFacts } from "@/lib/schedule";

export const VIDEO_UPLOAD_URL = "/api/bff/api/v1/schedule/videos";
const PROBE_TIMEOUT_MS = 15_000;

/** What a <video> element can tell about the file. Duration and size stay null when this
 * browser cannot open it (HEVC without a decoder, for example): the API still checks them. */
export function probeVideo(file: File): Promise<VideoFacts> {
  const base: VideoFacts = {
    type: file.type,
    name: file.name,
    sizeBytes: file.size,
    durationSec: null,
    width: null,
    height: null,
  };
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement("video");
    let settled = false;
    const finish = (facts: VideoFacts) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      video.removeAttribute("src");
      video.load();
      URL.revokeObjectURL(url);
      resolve(facts);
    };
    const timer = setTimeout(() => finish(base), PROBE_TIMEOUT_MS);
    video.preload = "metadata";
    video.muted = true;
    video.onloadedmetadata = () =>
      finish({
        ...base,
        durationSec: Number.isFinite(video.duration) ? video.duration : null,
        // Already turned for phone videos recorded with a rotation.
        width: video.videoWidth || null,
        height: video.videoHeight || null,
      });
    video.onerror = () => finish(base);
    video.src = url;
  });
}

/** Sends the file with progress (fetch has no upload progress, XMLHttpRequest does). */
export function uploadVideo(file: File, onProgress: (percent: number) => void): Promise<Media> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", VIDEO_UPLOAD_URL);
    xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.min(99, Math.floor((event.loaded / event.total) * 100)));
      }
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        body = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(100);
        resolve(body as Media);
        return;
      }
      // A 413 may come from the gateway (Caddy, a tunnel) without our JSON envelope.
      const info =
        xhr.status === 413
          ? { code: "too_large", message: "video larger than 300 MB", fields: {} }
          : parseApiError(body);
      reject(new ApiCallError(info, xhr.status));
    };
    xhr.onerror = () =>
      reject(
        new ApiCallError({ code: "network", message: messages.common.loadFailed, fields: {} }, 0),
      );
    xhr.send(file);
  });
}
