import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { extractLocalAudioClip, localClipUnavailable } from "./localAudioClip";

const realtime = vi.hoisted(() => ({ extract: vi.fn(), unavailable: vi.fn(() => "") }));
vi.mock("./realtimeAudioClip", () => ({
  extractLocalAudioClip: realtime.extract,
  localClipUnavailable: realtime.unavailable,
}));
let workers: TestWorker[];
class TestWorker {
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onmessageerror: ((event: Event) => void) | null = null;
  postMessage = vi.fn();
  terminate = vi.fn();
  constructor() {
    workers.push(this);
  }
  send(data: unknown) {
    this.onmessage?.({ data } as MessageEvent);
  }
}
beforeEach(() => {
  workers = [];
  vi.useFakeTimers();
  vi.stubGlobal("AudioDecoder", class {});
  vi.stubGlobal("Worker", TestWorker);
  realtime.extract.mockReset().mockResolvedValue(new File(["slow"], "slow.webm"));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
it("优先worker离线提取，进度转发，收到WAV立刻完成并终止worker", async () => {
  const progress = vi.fn();
  const file = new File(["long"], "lecture.mp4");
  const result = extractLocalAudioClip(file, { start: 180, end: 190, onProgress: progress });
  expect(workers).toHaveLength(1);
  expect(workers[0].postMessage).toHaveBeenCalledWith({ file, start: 180, end: 190 });
  workers[0].send({ type: "progress", seconds: 5 });
  workers[0].send({ type: "done", buffer: new ArrayBuffer(100) });
  const clip = await result;
  expect(clip.name).toBe("lecture-reference.wav");
  expect(clip.type).toBe("audio/wav");
  expect(progress).toHaveBeenCalledWith(5);
  expect(workers[0].terminate).toHaveBeenCalledOnce();
  expect(realtime.extract).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});
it("取消立即终止worker，不等待解码或发起兼容提取", async () => {
  const controller = new AbortController();
  const result = extractLocalAudioClip(new File([], "x"), {
    start: 0,
    end: 10,
    signal: controller.signal,
  });
  controller.abort();
  await expect(result).rejects.toThrow(/取消/);
  expect(workers[0].terminate).toHaveBeenCalledOnce();
  expect(realtime.extract).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});
it("失败和超时均释放worker，失败不会悄悄执行实时录制", async () => {
  const result = extractLocalAudioClip(new File([], "x"), { start: 0, end: 10 });
  workers[0].send({ type: "error", message: "无法解码" });
  await expect(result).rejects.toThrow(/无法解码/);
  expect(workers[0].terminate).toHaveBeenCalledOnce();
  const pending = extractLocalAudioClip(new File([], "x"), { start: 0, end: 10 });
  const rejection = expect(pending).rejects.toThrow(/超时/);
  vi.advanceTimersByTime(120_000);
  await rejection;
  expect(workers[1].terminate).toHaveBeenCalledOnce();
  expect(realtime.extract).not.toHaveBeenCalled();
});
it("HTTP等无WebCodecs环境及用户主动兼容提取沿用实时方案", async () => {
  await extractLocalAudioClip(new File([], "x"), { start: 0, end: 10, mode: "realtime" });
  expect(realtime.extract).toHaveBeenCalledOnce();
  vi.stubGlobal("AudioDecoder", undefined);
  expect(localClipUnavailable()).toBe("");
  await extractLocalAudioClip(new File([], "x"), { start: 0, end: 10 });
  expect(realtime.extract).toHaveBeenCalledTimes(2);
  expect(workers).toHaveLength(0);
});
it.each([
  { start: -1, end: 10 },
  { start: 0, end: 31 },
  { start: 0, end: 4 },
])("无效区间在启动worker前拒绝 %o", async (range) => {
  await expect(extractLocalAudioClip(new File([], "x"), range)).rejects.toThrow(/5–30/);
  expect(workers).toHaveLength(0);
});

it("启动前已取消时不创建worker，空输出或worker加载错误都释放资源", async () => {
  const controller = new AbortController();
  controller.abort();
  await expect(
    extractLocalAudioClip(new File([], "x"), { start: 0, end: 10, signal: controller.signal }),
  ).rejects.toThrow(/取消/);
  expect(workers).toHaveLength(0);
  const empty = extractLocalAudioClip(new File([], "x"), { start: 0, end: 10 });
  workers[0].send({ type: "done", buffer: new ArrayBuffer(44) });
  await expect(empty).rejects.toThrow(/音频/);
  const failed = extractLocalAudioClip(new File([], "x"), { start: 0, end: 10 });
  workers[1].onerror?.(new Event("error"));
  await expect(failed).rejects.toThrow(/失败/);
  expect(workers.every((worker) => worker.terminate.mock.calls.length === 1)).toBe(true);
  expect(vi.getTimerCount()).toBe(0);
});
