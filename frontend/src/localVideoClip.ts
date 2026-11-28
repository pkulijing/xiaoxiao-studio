import { MAX_VIDEO_BYTES, MIN_VIDEO_SECONDS } from "./videoClipRange";

export { MAX_VIDEO_BYTES, MIN_VIDEO_SECONDS, videoRangeError } from "./videoClipRange";
export type VideoClipOptions = {
  start: number;
  end: number;
  signal?: AbortSignal;
  onProgress?: (fraction: number) => void;
};
export function localVideoClipUnavailable(): string {
  return typeof Worker === "undefined" ||
    typeof globalThis.VideoDecoder === "undefined" ||
    typeof globalThis.VideoEncoder === "undefined" ||
    typeof OffscreenCanvas === "undefined"
    ? "当前浏览器无法本地截取，可主动选择上传原视频由服务器截取（最大 200 MiB）。"
    : "";
}
export function extractLocalVideoClip(
  file: File,
  { start, end, signal, onProgress }: VideoClipOptions,
): Promise<File> {
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    start < 0 ||
    end - start < MIN_VIDEO_SECONDS - 1e-9
  )
    return Promise.reject(new Error("选段至少保留一帧，开始时间不能小于 0。"));
  if (signal?.aborted) return Promise.reject(new DOMException("截取已取消", "AbortError"));
  const unavailable = localVideoClipUnavailable();
  if (unavailable) return Promise.reject(new Error(unavailable));
  return new Promise((resolve, reject) => {
    let worker: Worker | undefined;
    let settled = false;
    function finish(error?: Error, buffer?: ArrayBuffer) {
      if (settled) return;
      settled = true;
      signal?.removeEventListener("abort", cancel);
      worker?.terminate();
      if (error) reject(error);
      else if (buffer)
        resolve(
          new File([buffer], `${file.name.replace(/\.[^.]+$/, "")}-clip.mp4`, {
            type: "video/mp4",
          }),
        );
    }
    function cancel() {
      finish(new DOMException("截取已取消", "AbortError"));
    }
    try {
      worker = new Worker(new URL("./videoClip.worker.ts", import.meta.url), { type: "module" });
      worker.onmessage = ({ data }) => {
        if (settled) return;
        if (data.type === "progress") onProgress?.(data.fraction);
        else if (data.type === "error") finish(new Error(data.message));
        else if (data.type === "done") {
          if (
            !(data.buffer instanceof ArrayBuffer) ||
            !data.buffer.byteLength ||
            data.buffer.byteLength > MAX_VIDEO_BYTES
          )
            finish(new Error("本地截取结果为空或过大，未上传原视频。"));
          else finish(undefined, data.buffer);
        }
      };
      worker.onerror = () => finish(new Error("本地视频截取失败，请尝试服务器截取。"));
      worker.onmessageerror = () => finish(new Error("无法读取截取结果，请重试。"));
      signal?.addEventListener("abort", cancel, { once: true });
      if (signal?.aborted) {
        cancel();
        return;
      }
      worker.postMessage({ file, start, end });
    } catch (error) {
      finish(error instanceof Error ? error : new Error("本地截取失败。"));
    }
  });
}
