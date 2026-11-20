import { beforeEach, expect, it, vi } from "vitest";
import { extractFastAudioClip } from "./fastAudioClip";

const state = vi.hoisted(() => ({
  dispose: vi.fn(),
  canDecode: vi.fn(),
  duration: 20,
  samples: [] as { timestamp: number; data: number[][]; closed: boolean }[],
  range: vi.fn(),
  failCopy: false,
}));
vi.mock("mediabunny", () => ({
  ALL_FORMATS: [],
  BlobSource: class {},
  Input: class {
    dispose = state.dispose;
    async getPrimaryAudioTrack() {
      return {
        canDecode: state.canDecode,
        computeDuration: async () => state.duration,
        getSampleRate: async () => 10,
      };
    }
  },
  AudioSampleSink: class {
    async *samples(start: number, end: number) {
      state.range(start, end);
      for (const item of state.samples) {
        yield {
          timestamp: item.timestamp,
          sampleRate: 10,
          numberOfFrames: item.data[0].length,
          numberOfChannels: item.data.length,
          copyTo: (out: Float32Array, options: { planeIndex: number }) => {
            if (state.failCopy) throw new Error("copy failed");
            out.set(item.data[options.planeIndex]);
          },
          close: () => {
            item.closed = true;
          },
        };
      }
    }
  },
}));
beforeEach(() => {
  vi.clearAllMocks();
  state.canDecode.mockResolvedValue(true);
  state.duration = 20;
  state.failCopy = false;
  state.samples = [
    { timestamp: 0, data: [Array(100).fill(0.5), Array(100).fill(0)], closed: false },
  ];
});
it("按所选区间离线裁剪，混成立体声均值的单声道PCM WAV，不等待播放", async () => {
  const progress = vi.fn();
  const result = await extractFastAudioClip(new File(["source"], "long.mp4"), 2, 7, progress);
  const view = new DataView(result);
  expect(state.range).toHaveBeenCalledWith(2, 7);
  expect(result.byteLength).toBe(44 + 50 * 2);
  expect(view.getUint16(22, true)).toBe(1);
  expect(view.getUint32(24, true)).toBe(10);
  expect(view.getInt16(44, true)).toBe(8192);
  expect(progress).toHaveBeenLastCalledWith(5);
  expect(state.samples[0].closed).toBe(true);
  expect(state.dispose).toHaveBeenCalledOnce();
});
it("保留选段内采样位置和静音间隙，裁掉起点前及终点后的数据", async () => {
  state.samples = [
    { timestamp: 1, data: [Array(30).fill(-1)], closed: false },
    { timestamp: 5, data: [Array(30).fill(1)], closed: false },
  ];
  const result = new DataView(await extractFastAudioClip(new File([], "x.wav"), 2, 7));
  expect(result.getInt16(44, true)).toBe(-32768);
  expect(result.getInt16(44 + 20 * 2, true)).toBe(0);
  expect(result.getInt16(44 + 30 * 2, true)).toBe(32767);
  expect(result.byteLength).toBe(144);
});
it("源不足选段时拒绝，不把补零误报成成功", async () => {
  state.duration = 6;
  await expect(extractFastAudioClip(new File([], "x"), 2, 7)).rejects.toThrow(/末尾/);
  expect(state.dispose).toHaveBeenCalledOnce();
});
it("无可解码音轨与无输出时失败并回收输入", async () => {
  state.canDecode.mockResolvedValue(false);
  await expect(extractFastAudioClip(new File([], "x"), 2, 7)).rejects.toThrow(/解码/);
  state.canDecode.mockResolvedValue(true);
  state.samples = [];
  await expect(extractFastAudioClip(new File([], "x"), 2, 7)).rejects.toThrow(/音频/);
  expect(state.dispose).toHaveBeenCalledTimes(2);
});
it("样本读取异常仍关闭当前样本并回收输入", async () => {
  state.failCopy = true;
  await expect(extractFastAudioClip(new File([], "x"), 2, 7)).rejects.toThrow();
  expect(state.samples[0].closed).toBe(true);
  expect(state.dispose).toHaveBeenCalledOnce();
});
