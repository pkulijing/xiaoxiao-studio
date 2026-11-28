import { ApiError, type ImageFile, submissionOrigin } from "./api";

export type UploadProgress = { phase: "upload" | "processing"; percent: number | null };
export const initialUploadProgress: UploadProgress = { phase: "upload", percent: null };

/** Keep slow transfers alive; only a response confirms that the asset is ready. */
export function uploadMedia(
  path:
    | "/files"
    | "/assets/video"
    | "/audio/source"
    | "/audio/reference"
    | "/video-head-swaps/source"
    | "/video/clip",
  body: FormData,
  csrf: string | null,
  signal: AbortSignal,
  onProgress: (progress: UploadProgress) => void,
): Promise<ImageFile> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("上传已取消", "AbortError"));
      return;
    }
    const xhr = new XMLHttpRequest();
    let settled = false;
    let transferred = false;
    const cancel = () => xhr.abort();
    const cleanup = () => {
      settled = true;
      signal.removeEventListener("abort", cancel);
      xhr.upload.onprogress = xhr.upload.onload = null;
      xhr.onload = xhr.onerror = xhr.ontimeout = xhr.onabort = null;
    };
    const fail = (error: Error) => {
      if (settled) return;
      cleanup();
      reject(error);
    };
    try {
      xhr.open("POST", `/api${path}`);
      if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
      if (submissionOrigin() === "development")
        xhr.setRequestHeader("X-MiniMax-Origin", "development");
      // 0 disables the total request deadline, including slow active uploads.
      xhr.timeout = 0;
      xhr.upload.onprogress = (event) => {
        if (settled || transferred) return;
        onProgress({
          phase: "upload",
          percent:
            event.lengthComputable && event.total > 0
              ? Math.max(0, Math.min(99, Math.floor((event.loaded / event.total) * 100)))
              : null,
        });
      };
      xhr.upload.onload = () => {
        if (settled) return;
        transferred = true;
        onProgress({ phase: "processing", percent: 100 });
      };
      xhr.onload = () => {
        if (settled) return;
        if (xhr.status === 401) window.dispatchEvent(new Event("studio-auth-required"));
        let response: unknown;
        try {
          response = JSON.parse(xhr.responseText);
        } catch {
          fail(new Error(`上传响应无效（${xhr.status}），请重试。`));
          return;
        }
        if (xhr.status < 200 || xhr.status >= 300) {
          const detail =
            response && typeof response === "object" && "detail" in response
              ? response.detail
              : null;
          fail(
            new ApiError(
              typeof detail === "string" ? detail : `上传失败（${xhr.status}）`,
              xhr.status,
            ),
          );
          return;
        }
        if (
          !response ||
          typeof response !== "object" ||
          !("id" in response) ||
          typeof response.id !== "string" ||
          !response.id
        ) {
          fail(new Error("上传响应缺少文件信息，请重试。"));
          return;
        }
        cleanup();
        resolve(response as ImageFile);
      };
      xhr.onerror = () => fail(new Error("网络连接中断，上传失败，请重试。"));
      xhr.ontimeout = () => fail(new Error("连接等待超时，上传失败，请重试。"));
      xhr.onabort = () => fail(new DOMException("上传已取消", "AbortError"));
      signal.addEventListener("abort", cancel, { once: true });
      onProgress(initialUploadProgress);
      if (signal.aborted) {
        fail(new DOMException("上传已取消", "AbortError"));
        return;
      }
      xhr.send(body);
    } catch (error) {
      fail(error instanceof Error ? error : new Error("上传失败，请重试。"));
    }
  });
}
