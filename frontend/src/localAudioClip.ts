import {
  extractLocalAudioClip as extractRealtimeAudioClip,
  localClipUnavailable as realtimeUnavailable,
} from "./realtimeAudioClip";

type ClipOptions = {
  start: number;
  end: number;
  signal?: AbortSignal;
  onProgress?: (seconds: number) => void;
  mode?: "fast" | "realtime";
};
export function fastLocalClipAvailable(): boolean {
  return typeof globalThis.AudioDecoder !== "undefined" && typeof Worker !== "undefined";
}
export function localClipUnavailable(): string {
  return fastLocalClipAvailable() ? "" : realtimeUnavailable();
}
export function extractLocalAudioClip(file: File, options: ClipOptions): Promise<File> {
  const { start, end, signal, onProgress } = options;
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    start < 0 ||
    end - start < 5 ||
    end - start > 30
  )
    return Promise.reject(new Error("本地选段须为 5–30 秒。"));
  if (signal?.aborted) return Promise.reject(new Error("本地提取已取消。"));
  if (options.mode === "realtime" || !fastLocalClipAvailable())
    // 同步进入兼容路径，保留点击手势中的 resume/play。
    return extractRealtimeAudioClip(file, options);
  return new Promise<File>((resolve, reject) => {
    let worker: Worker | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let settled = false;
    function finish(error?: Error, result?: File) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", cancelled);
      worker?.terminate();
      if (error) reject(error);
      else if (result) resolve(result);
    }
    function cancelled() {
      finish(new Error("本地提取已取消。"));
    }
    try {
      worker = new Worker(new URL("./audioClip.worker.ts", import.meta.url), { type: "module" });
      worker.onmessage = ({ data }) => {
        if (settled) return;
        if (data.type === "progress") onProgress?.(data.seconds);
        else if (data.type === "error") finish(new Error(data.message));
        else if (data.type === "done") {
          if (!(data.buffer instanceof ArrayBuffer) || data.buffer.byteLength <= 44) {
            finish(new Error("未提取到有效音频，请尝试兼容提取。"));
            return;
          }
          finish(
            undefined,
            new File([data.buffer], `${file.name.replace(/\.[^.]+$/, "")}-reference.wav`, {
              type: "audio/wav",
            }),
          );
        }
      };
      worker.onerror = () => finish(new Error("快速提取失败，请尝试兼容提取。"));
      worker.onmessageerror = () => finish(new Error("无法读取提取结果，请重试。"));
      signal?.addEventListener("abort", cancelled, { once: true });
      timer = setTimeout(() => finish(new Error("快速提取超时，请尝试兼容提取。")), 120_000);
      worker.postMessage({ file, start, end });
    } catch (error) {
      finish(error instanceof Error ? error : new Error("快速提取失败。"));
    }
  });
}
