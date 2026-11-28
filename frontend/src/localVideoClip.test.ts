import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { extractLocalVideoClip, localVideoClipUnavailable } from "./localVideoClip";

const workers: FakeWorker[] = [];
class FakeWorker {
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onerror: (() => void) | null = null;
  onmessageerror: (() => void) | null = null;
  postMessage = vi.fn();
  terminate = vi.fn();
  constructor() {
    workers.push(this);
  }
  emit(data: unknown) {
    this.onmessage?.({ data });
  }
}
beforeEach(() => {
  workers.length = 0;
  vi.stubGlobal("Worker", FakeWorker);
  vi.stubGlobal("VideoDecoder", class {});
  vi.stubGlobal("VideoEncoder", class {});
  vi.stubGlobal("OffscreenCanvas", class {});
});
afterEach(() => vi.unstubAllGlobals());
it("worker receives only source and requested range, returns a named MP4 and releases", async () => {
  const file = new File(["long"], "long.mp4");
  const progress = vi.fn();
  const pending = extractLocalVideoClip(file, { start: 60, end: 660, onProgress: progress });
  expect(workers[0].postMessage).toHaveBeenCalledWith({ file, start: 60, end: 660 });
  workers[0].emit({ type: "progress", fraction: 0.5 });
  expect(progress).toHaveBeenCalledWith(0.5);
  workers[0].emit({ type: "done", buffer: new ArrayBuffer(100) });
  const result = await pending;
  expect(result.name).toBe("long-clip.mp4");
  expect(result.type).toBe("video/mp4");
  expect(result.size).toBe(100);
  expect(workers[0].terminate).toHaveBeenCalledOnce();
});
it("abort terminates immediately, ignores late results and supports another extraction", async () => {
  const abort = new AbortController();
  const pending = extractLocalVideoClip(new File([], "x.mp4"), {
    start: 0,
    end: 60,
    signal: abort.signal,
  });
  abort.abort();
  await expect(pending).rejects.toThrow(/取消/);
  expect(workers[0].terminate).toHaveBeenCalledOnce();
  workers[0].emit({ type: "done", buffer: new ArrayBuffer(20) });
  const retry = extractLocalVideoClip(new File([], "x.mp4"), { start: 0, end: 0.05 });
  workers[1].emit({ type: "done", buffer: new ArrayBuffer(20) });
  await expect(retry).resolves.toBeInstanceOf(File);
});
it.each(["error", "messageerror", "empty"])(
  "worker %s rejects and releases resources",
  async (type) => {
    const pending = extractLocalVideoClip(new File([], "x.mp4"), { start: 0, end: 1 });
    if (type === "error") workers[0].onerror?.();
    else if (type === "messageerror") workers[0].onmessageerror?.();
    else workers[0].emit({ type: "done", buffer: new ArrayBuffer(0) });
    await expect(pending).rejects.toThrow();
    expect(workers[0].terminate).toHaveBeenCalledOnce();
  },
);
it("invalid range and pre-aborted requests never create a worker", async () => {
  const file = new File([], "x.mp4");
  await expect(extractLocalVideoClip(file, { start: 1, end: 1.01 })).rejects.toThrow();
  const abort = new AbortController();
  abort.abort();
  await expect(
    extractLocalVideoClip(file, { start: 0, end: 1, signal: abort.signal }),
  ).rejects.toThrow(/取消/);
  expect(workers).toHaveLength(0);
});
it("unsupported browsers report an explicit server option", () => {
  vi.stubGlobal("VideoEncoder", undefined);
  expect(localVideoClipUnavailable()).toMatch(/服务器/);
});
