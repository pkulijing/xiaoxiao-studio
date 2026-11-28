import { beforeEach, expect, it, vi } from "vitest";
import { convertVideoClip } from "./fastVideoClip";

const state = vi.hoisted(() => ({
  init: vi.fn(),
  dispose: vi.fn(),
  cancel: vi.fn(),
  execute: vi.fn(),
  duration: 700,
  video: { kind: "video" },
  audio: null as object | null,
  valid: true,
  discarded: [] as { track: object; reason: string }[],
  target: null as null | { buffer: ArrayBuffer | null },
}));
vi.mock("mediabunny", () => ({
  ALL_FORMATS: [],
  BlobSource: class {},
  Input: class {
    dispose = state.dispose;
    async getPrimaryVideoTrack() {
      return state.video;
    }
    async getPrimaryAudioTrack() {
      return state.audio;
    }
    async computeDuration() {
      return state.duration;
    }
  },
  BufferTarget: class {
    buffer = new ArrayBuffer(100);
    constructor() {
      state.target = this;
    }
  },
  Mp4OutputFormat: class {},
  Output: class {},
  Conversion: {
    init: async (options: unknown) => {
      state.init(options);
      return {
        isValid: state.valid,
        discardedTracks: state.discarded,
        utilizedTracks: [state.video, ...(state.audio ? [state.audio] : [])],
        execute: state.execute,
        cancel: state.cancel,
      };
    },
  },
}));
beforeEach(() => {
  vi.clearAllMocks();
  state.valid = true;
  state.audio = null;
  state.discarded = [];
  state.duration = 700;
  state.execute.mockResolvedValue(undefined);
});
it.each([false, true])("准确裁剪长于八秒范围，保留视频%s音轨且不改尺寸", async (sound) => {
  state.audio = sound ? { kind: "audio" } : null;
  const result = await convertVideoClip(new File(["src"], "v.mp4"), 100, 650);
  expect(result.byteLength).toBe(100);
  expect(state.init).toHaveBeenCalledWith(
    expect.objectContaining({
      trim: { start: 100, end: 650 },
      copy: false,
      tracks: "primary",
      video: expect.objectContaining({ codec: "avc" }),
      audio: expect.objectContaining({ codec: "aac" }),
    }),
  );
  expect(state.init.mock.calls[0][0].video.width).toBeUndefined();
  expect(state.dispose).toHaveBeenCalledOnce();
});
it("音轨被静默丢弃不能当作成功", async () => {
  state.audio = { kind: "audio" };
  state.discarded = [{ track: state.audio, reason: "undecodable_source_codec" }];
  await expect(convertVideoClip(new File([], "x.mp4"), 0, 10)).rejects.toThrow(/音轨|保留/);
  expect(state.execute).not.toHaveBeenCalled();
  expect(state.cancel).toHaveBeenCalled();
  expect(state.dispose).toHaveBeenCalled();
});
it("无效转换、源不足选段和执行失败均释放资源", async () => {
  state.valid = false;
  await expect(convertVideoClip(new File([], "x.mp4"), 0, 10)).rejects.toThrow();
  state.valid = true;
  await expect(convertVideoClip(new File([], "x.mp4"), 0, 701)).rejects.toThrow();
  state.execute.mockRejectedValue(new Error("decode"));
  await expect(convertVideoClip(new File([], "x.mp4"), 0, 10)).rejects.toThrow("decode");
  expect(state.dispose).toHaveBeenCalledTimes(3);
});
