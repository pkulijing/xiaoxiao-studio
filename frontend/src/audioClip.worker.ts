import { extractFastAudioClip } from "./fastAudioClip";

const worker = globalThis as unknown as {
  onmessage: (event: MessageEvent<{ file: File; start: number; end: number }>) => void;
  postMessage: (message: unknown, transfer?: Transferable[]) => void;
};
worker.onmessage = async ({ data: { file, start, end } }) => {
  try {
    let previous = -1;
    const buffer = await extractFastAudioClip(file, start, end, (seconds) => {
      // 批量解码可能每秒数千帧，限制进度消息数量。
      if (seconds - previous >= 0.1 || seconds >= end - start) {
        previous = seconds;
        worker.postMessage({ type: "progress", seconds });
      }
    });
    worker.postMessage({ type: "done", buffer }, [buffer]);
  } catch (error) {
    worker.postMessage({
      type: "error",
      message: error instanceof Error ? error.message : "快速提取失败。",
    });
  }
};
