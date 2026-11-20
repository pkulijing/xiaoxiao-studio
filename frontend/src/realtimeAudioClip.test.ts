import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { extractLocalAudioClip, localClipUnavailable } from "./realtimeAudioClip";

let media: HTMLAudioElement;
let ctx: {
  resume: ReturnType<typeof vi.fn>;
  close: ReturnType<typeof vi.fn>;
  state: string;
  createMediaElementSource: ReturnType<typeof vi.fn>;
  createMediaStreamDestination: ReturnType<typeof vi.fn>;
};
let stopTrack: ReturnType<typeof vi.fn>;
let source: { connect: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> };
let destination: { stream: MediaStream; disconnect: ReturnType<typeof vi.fn> };
let recorders: Recorder[];
let empty = false;
class Recorder {
  static isTypeSupported(type: string) {
    return type === "audio/webm;codecs=opus";
  }
  state = "inactive";
  mimeType = "audio/webm;codecs=opus";
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(
    _stream: MediaStream,
    public options: MediaRecorderOptions,
  ) {
    recorders.push(this);
  }
  start() {
    this.state = "recording";
  }
  pause() {
    this.state = "paused";
  }
  resume() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({
      data: new Blob(empty ? [] : [new Uint8Array(1024)], { type: this.mimeType }),
    } as BlobEvent);
    this.onstop?.();
  }
}
beforeEach(() => {
  vi.useFakeTimers();
  recorders = [];
  empty = false;
  vi.stubGlobal("isSecureContext", false);
  stopTrack = vi.fn();
  source = { connect: vi.fn(), disconnect: vi.fn() };
  destination = {
    stream: { getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream,
    disconnect: vi.fn(),
  };
  ctx = {
    state: "running",
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
    createMediaElementSource: vi.fn(() => source),
    createMediaStreamDestination: vi.fn(() => destination),
  };
  vi.stubGlobal(
    "AudioContext",
    class {
      state = ctx.state;
      resume = ctx.resume;
      close = ctx.close;
      createMediaElementSource = ctx.createMediaElementSource;
      createMediaStreamDestination = ctx.createMediaStreamDestination;
    },
  );
  vi.stubGlobal("MediaRecorder", Recorder);
  vi.stubGlobal(
    "URL",
    Object.assign(URL, {
      createObjectURL: vi.fn(() => "blob:long-file"),
      revokeObjectURL: vi.fn(),
    }),
  );
  media = document.createElement("audio");
  Object.defineProperty(media, "readyState", { value: 4 });
  Object.defineProperty(media, "duration", { value: 3300 });
  vi.spyOn(media, "play").mockResolvedValue();
  vi.spyOn(media, "pause").mockImplementation(() => {});
  vi.spyOn(media, "load").mockImplementation(() => {});
  const create = document.createElement.bind(document);
  vi.spyOn(document, "createElement").mockImplementation((tag, options) =>
    tag === "audio" ? media : create(tag, options),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
function start() {
  media.dispatchEvent(new Event("loadedmetadata"));
  media.dispatchEvent(new Event("seeked"));
}
it("HTTP长文件只seek所选12秒，点击同步启动context/play，输出短音频并释放资源", async () => {
  const progress = vi.fn();
  const file = new File(["14MB simulated long source"], "lecture.mp4", { type: "video/mp4" });
  const promise = extractLocalAudioClip(file, { start: 180, end: 192, onProgress: progress });
  expect(ctx.resume).toHaveBeenCalledOnce();
  expect(media.play).toHaveBeenCalledOnce();
  start();
  expect(media.currentTime).toBe(180);
  expect(recorders[0].state).toBe("recording");
  expect(recorders[0].options.audioBitsPerSecond).toBe(64000);
  expect(source.connect).toHaveBeenCalledWith(destination);
  expect(media.muted).toBe(false);
  media.currentTime = 192;
  vi.advanceTimersByTime(50);
  const clip = await promise;
  expect(clip.type).toContain("audio/webm");
  expect(clip.size).toBe(1024);
  expect(clip.name).toMatch(/\.webm$/);
  expect(ctx.close).toHaveBeenCalledOnce();
  expect(stopTrack).toHaveBeenCalledOnce();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:long-file");
  expect(vi.getTimerCount()).toBe(0);
});
it("取消正在提取时停止recorder/媒体/track并关闭context，取消不产生输出", async () => {
  const controller = new AbortController();
  const promise = extractLocalAudioClip(new File(["src"], "source.mp4"), {
    start: 180,
    end: 192,
    signal: controller.signal,
  });
  start();
  controller.abort();
  await expect(promise).rejects.toThrow(/取消/);
  expect(recorders[0].state).toBe("inactive");
  expect(media.pause).toHaveBeenCalled();
  expect(source.disconnect).toHaveBeenCalled();
  expect(ctx.close).toHaveBeenCalledOnce();
  expect(stopTrack).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});
it("空录制结果明确失败，不能作为成功片段上传", async () => {
  empty = true;
  const promise = extractLocalAudioClip(new File(["src"], "source.mp4"), { start: 180, end: 192 });
  start();
  media.currentTime = 192;
  vi.advanceTimersByTime(50);
  await expect(promise).rejects.toThrow(/没有.*音频|无效/);
  expect(ctx.close).toHaveBeenCalledOnce();
});
it("浏览器缺失能力明确说明，不把HTTP误判为必须使用麦克风", async () => {
  vi.stubGlobal("AudioContext", undefined);
  expect(localClipUnavailable()).toMatch(/不支持.*本地/);
  await expect(
    extractLocalAudioClip(new File(["src"], "source.mp4"), { start: 180, end: 192 }),
  ).rejects.toThrow(/不支持.*本地/);
  expect(media.play).not.toHaveBeenCalled();
});
