import { ApiError, type ImageFile, submissionOrigin } from "./api";

/** XHR preserves upload progress without buffering a long source in browser memory. */
export function uploadAudioSource(
  file: File,
  csrf: string | null,
  signal: AbortSignal,
  onProgress: (percent: number) => void,
): Promise<ImageFile> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("上传已取消", "AbortError"));
      return;
    }
    const xhr = new XMLHttpRequest();
    const cancel = () => xhr.abort();
    const cleanup = () => {
      signal.removeEventListener("abort", cancel);
      xhr.upload.onprogress = null;
      xhr.onload = xhr.onerror = xhr.ontimeout = xhr.onabort = null;
    };
    const fail = (error: Error) => {
      cleanup();
      reject(error);
    };
    xhr.open("POST", "/api/audio/source");
    // Same-origin XHR sends the session cookie by default.
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    if (submissionOrigin() === "development")
      xhr.setRequestHeader("X-MiniMax-Origin", "development");
    xhr.timeout = 30 * 60_000;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0)
        onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status === 401) window.dispatchEvent(new Event("studio-auth-required"));
      let body: unknown;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        fail(new Error(`上传响应无效（${xhr.status}），请重试。`));
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
        fail(
          new ApiError(
            typeof detail === "string" ? detail : `上传失败（${xhr.status}）`,
            xhr.status,
          ),
        );
        return;
      }
      if (!body || typeof body !== "object" || !("id" in body) || typeof body.id !== "string") {
        fail(new Error("上传响应缺少音频信息，请重试。"));
        return;
      }
      cleanup();
      resolve(body as ImageFile);
    };
    xhr.onerror = () => fail(new Error("网络连接中断，上传失败，请重试。"));
    xhr.ontimeout = () => fail(new Error("上传超时（30 分钟），请检查网络后重试。"));
    xhr.onabort = () => fail(new DOMException("上传已取消", "AbortError"));
    signal.addEventListener("abort", cancel, { once: true });
    const body = new FormData();
    body.append("file", file);
    try {
      xhr.send(body);
    } catch (error) {
      fail(error instanceof Error ? error : new Error("上传失败，请重试。"));
    }
  });
}
