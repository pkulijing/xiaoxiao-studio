import { convertVideoClip } from "./fastVideoClip";

const worker = globalThis as unknown as {
  onmessage: (event: MessageEvent<{ file: File; start: number; end: number }>) => void;
  postMessage: (data: unknown, transfer?: Transferable[]) => void;
};
worker.onmessage = async ({ data: { file, start, end } }) => {
  try {
    let previous = -1;
    const buffer = await convertVideoClip(file, start, end, (fraction) => {
      if (fraction - previous >= 0.01 || fraction === 1) {
        previous = fraction;
        worker.postMessage({ type: "progress", fraction });
      }
    });
    worker.postMessage({ type: "done", buffer }, [buffer]);
  } catch (error) {
    worker.postMessage({
      type: "error",
      message: error instanceof Error ? error.message : "本地视频截取失败。",
    });
  }
};
