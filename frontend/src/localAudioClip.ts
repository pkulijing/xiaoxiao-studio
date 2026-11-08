/** 只顺序解码所选区间，不把长音频展开成整片 PCM，也不申请麦克风权限。 */
type ClipOptions = {
  start: number;
  end: number;
  signal?: AbortSignal;
  onProgress?: (seconds: number) => void;
};
function contextConstructor() {
  return (
    globalThis.AudioContext ??
    (globalThis as typeof globalThis & { webkitAudioContext?: typeof AudioContext })
      .webkitAudioContext
  );
}
function recordingType() {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function")
    return undefined;
  return ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((type) =>
    MediaRecorder.isTypeSupported(type),
  );
}
export function localClipUnavailable(): string {
  return !contextConstructor() || !recordingType()
    ? "当前浏览器不支持本地音频提取，请更换浏览器；或主动选择整段上传，由服务器截取。"
    : "";
}
export function extractLocalAudioClip(file: File, options: ClipOptions): Promise<File> {
  const { start, end, signal, onProgress } = options;
  const unsupported = localClipUnavailable();
  if (unsupported) return Promise.reject(new Error(unsupported));
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    start < 0 ||
    end - start < 5 ||
    end - start > 30
  )
    return Promise.reject(new Error("本地选段须为 5–30 秒。"));
  if (signal?.aborted) return Promise.reject(new Error("本地提取已取消。"));
  // Promise 执行器同步运行：AudioContext.resume 与 media.play 都留在点击手势中。
  return new Promise<File>((resolve, reject) => {
    let context: AudioContext | undefined;
    let media: HTMLAudioElement | undefined;
    let source: MediaElementAudioSourceNode | undefined;
    let destination: MediaStreamAudioDestinationNode | undefined;
    let recorder: MediaRecorder | undefined;
    let objectUrl: string | undefined;
    let interval: number | undefined;
    let deadline: number | undefined;
    let settled = false;
    let finishing = false;
    let metadataReady = false;
    const chunks: Blob[] = [];
    const listeners: [string, EventListener][] = [];
    const mimeType = recordingType();
    function cleanup() {
      signal?.removeEventListener("abort", cancelled);
      window.clearInterval(interval);
      window.clearTimeout(deadline);
      if (media) {
        for (const [event, listener] of listeners) media.removeEventListener(event, listener);
        media.pause();
        media.removeAttribute("src");
        media.load();
      }
      if (recorder) {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        recorder.onerror = null;
        if (recorder.state !== "inactive") recorder.stop();
      }
      for (const track of destination?.stream.getTracks() ?? []) track.stop();
      source?.disconnect();
      destination?.disconnect();
      if (context && context.state !== "closed") void context.close().catch(() => {});
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    }
    function finish(error?: Error, result?: File) {
      if (settled) return;
      settled = true;
      cleanup();
      if (error) reject(error);
      else if (result) resolve(result);
    }
    function cancelled() {
      finish(new Error("本地提取已取消。"));
    }
    function stop() {
      if (settled || finishing || !recorder || recorder.state === "inactive") return;
      finishing = true;
      recorder.stop();
      media?.pause();
    }
    function maybeStart() {
      if (
        settled ||
        !media ||
        !recorder ||
        finishing ||
        !metadataReady ||
        media.seeking ||
        media.readyState < 2 ||
        Math.abs(media.currentTime - start) > 0.3
      )
        return;
      if (recorder.state === "inactive") recorder.start(500);
    }
    function metadata() {
      if (settled || !media || metadataReady) return;
      if (!Number.isFinite(media.duration) || media.duration + 0.05 < end) {
        finish(new Error("无法读取源文件时长，或所选位置超过文件末尾。"));
        return;
      }
      metadataReady = true;
      media.currentTime = start;
      maybeStart();
    }
    function listen(event: string, listener: () => void) {
      media?.addEventListener(event, listener);
      listeners.push([event, listener]);
    }
    try {
      const Constructor = contextConstructor();
      if (!Constructor || !mimeType) throw new Error(unsupported || "浏览器不支持本地提取。");
      context = new Constructor();
      media = document.createElement("audio");
      media.preload = "metadata";
      // 不设置 muted；只连接录制 destination，绝不连接 context.destination 扬声器。
      source = context.createMediaElementSource(media);
      destination = context.createMediaStreamDestination();
      source.connect(destination);
      recorder = new MediaRecorder(destination.stream, { mimeType, audioBitsPerSecond: 64_000 });
      recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onstop = () => {
        if (settled) return;
        if (!finishing) {
          finish(new Error("本地音频提取意外停止，请保持页面在前台重试。"));
          return;
        }
        const type = recorder?.mimeType || mimeType;
        const blob = new Blob(chunks, { type });
        if (!blob.size) {
          finish(new Error("没有提取到有效音频，请检查源文件是否包含声音。"));
          return;
        }
        const extension = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        finish(
          undefined,
          new File([blob], `${file.name.replace(/\.[^.]+$/, "")}-reference.${extension}`, { type }),
        );
      };
      recorder.onerror = () => finish(new Error("浏览器无法录制所选音轨，请更换格式或浏览器。"));
      listen("loadedmetadata", metadata);
      listen("seeked", maybeStart);
      listen("canplay", maybeStart);
      listen("playing", () => {
        maybeStart();
        if (recorder?.state === "paused") recorder.resume();
      });
      listen("waiting", () => {
        if (recorder?.state === "recording") recorder.pause();
      });
      listen("error", () =>
        finish(new Error("浏览器无法解码该文件，请更换格式或主动选择整段上传。")),
      );
      listen("ended", () => {
        if (media && media.currentTime + 0.15 >= end) stop();
        else finish(new Error("源文件提前结束，无法提取完整选段。"));
      });
      objectUrl = URL.createObjectURL(file);
      media.src = objectUrl;
      signal?.addEventListener("abort", cancelled, { once: true });
      interval = window.setInterval(() => {
        if (!media || settled) return;
        if (recorder?.state !== "inactive")
          onProgress?.(Math.max(0, Math.min(end - start, media.currentTime - start)));
        if (metadataReady && media.currentTime >= end) stop();
      }, 50);
      deadline = window.setTimeout(
        () => finish(new Error("本地提取超时，请保持页面在前台并重试。")),
        Math.max(45, (end - start) * 3 + 20) * 1000,
      );
      const resumed = context.resume();
      const playing = media.play();
      void resumed.catch(() =>
        finish(new Error("浏览器未允许音频处理，请再次点击截取，或更换浏览器。")),
      );
      void playing.catch(() =>
        finish(new Error("浏览器未允许播放本地文件，请先试听，再点击截取。")),
      );
      if (media.readyState >= 1) metadata();
    } catch (error) {
      finish(error instanceof Error ? error : new Error("本地音频提取失败。"));
    }
  });
}
