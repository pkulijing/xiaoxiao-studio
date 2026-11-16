import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { StoredInput, VoiceInputStore } from "./voiceInputStore";
import { VoiceUpload } from "./voiceUpload";

let storeIndex = 0;
class Store implements VoiceInputStore {
  readonly job = `test-job-${++storeIndex}`;
  state: StoredInput = { stream: "stream", next: 0, acknowledged: -1, samples: 0, frames: [] };
  fail = false;
  async open() {
    return structuredClone(this.state);
  }
  async put(_job: string, frame: StoredInput["frames"][number]) {
    if (this.fail) throw Error("quota");
    this.state.frames.push(structuredClone(frame));
    this.state.next = frame.sequence + 1;
  }
  async acknowledge(_job: string, sequence: number, samples: number) {
    this.state.acknowledged = sequence;
    this.state.samples = samples;
    this.state.frames = this.state.frames.filter((f) => f.sequence > sequence);
  }
}
beforeEach(() => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] }));
afterEach(() => vi.useRealTimers());
async function setup(store = new Store()) {
  const socket = { readyState: 1, bufferedAmount: 0, send: vi.fn() };
  const state = vi.fn(),
    error = vi.fn();
  const upload = new VoiceUpload(() => socket, state, error, {
    job: store.job,
    stream: "stream",
    store,
  });
  await upload.ready;
  upload.connect(-1, 0);
  return { upload, socket, state, error, store };
}
const packet = () => new ArrayBuffer(2560);
const data = (s: { send: ReturnType<typeof vi.fn> }) =>
  s.send.mock.calls.map(([v]) => v as ArrayBuffer);
it("确认迟到时保留全部音频，限制未确认在途数据", async () => {
  const { upload, socket, store } = await setup();
  for (let i = 0; i < 125; i++) upload.push(packet());
  await upload.settled();
  expect(store.state.frames).toHaveLength(125);
  expect(data(socket).length).toBeLessThanOrEqual(12);
  expect(upload.state.pendingSeconds).toBe(10);
  await upload.acknowledge(11, 15360);
  expect(store.state.frames).toHaveLength(113);
  expect(data(socket).length).toBeGreaterThan(12);
  upload.close();
});
it("断网10秒后按序全量补传，无缺块", async () => {
  const { upload, socket, store, error } = await setup();
  upload.disconnect();
  socket.readyState = 3;
  for (let i = 0; i < 125; i++) {
    const b = packet();
    new DataView(b).setUint32(0, i);
    upload.push(b);
  }
  await upload.settled();
  expect(store.state.frames).toHaveLength(125);
  socket.readyState = 1;
  upload.connect(-1, 0);
  for (let seq = 11; seq < 125; seq += 12) await upload.acknowledge(seq, (seq + 1) * 1280);
  await upload.acknowledge(124, 160000);
  expect(data(socket)).toHaveLength(125);
  expect(data(socket).map((b) => new DataView(b).getUint32(12))).toEqual(
    Array.from({ length: 125 }, (_, i) => i),
  );
  expect(upload.state.pendingSeconds).toBe(0);
  expect(error).not.toHaveBeenCalled();
  upload.close();
});
it("确认丢失后重连使用同序号重传，不依靠bufferedAmount删除", async () => {
  const { upload, socket, store } = await setup();
  upload.push(packet());
  await upload.settled();
  expect(store.state.frames).toHaveLength(1);
  upload.disconnect();
  upload.connect(-1, 0);
  expect(data(socket).map((b) => new DataView(b).getUint32(4))).toEqual([0, 0]);
  await upload.acknowledge(0, 1280);
  expect(store.state.frames).toHaveLength(0);
  upload.close();
});
it("满60秒暂停保留750帧，释放空间后用户恢复", async () => {
  const { upload, store } = await setup();
  upload.disconnect();
  for (let i = 0; i < 750; i++) upload.push(packet());
  await upload.settled();
  expect(upload.state.paused).toBe(true);
  expect(upload.state.pendingSeconds).toBe(60);
  expect(store.state.frames).toHaveLength(750);
  upload.connect(-1, 0);
  await upload.acknowledge(11, 15360);
  expect(upload.state.paused).toBe(true);
  upload.resumeCapture();
  expect(upload.state.paused).toBe(false);
  upload.close();
});
it("本地写入失败暂停，失败块仍在内存", async () => {
  const { upload, store, error } = await setup();
  upload.disconnect();
  store.fail = true;
  upload.push(packet());
  await upload.settled();
  expect(upload.state.paused).toBe(true);
  expect(upload.state.pendingSeconds).toBe(0.08);
  expect(error).toHaveBeenCalled();
  upload.close();
});
it("关闭后未确认块保留，新实例恢复相同流和序号", async () => {
  const { upload, store } = await setup();
  upload.disconnect();
  upload.push(packet());
  await upload.settled();
  upload.close();
  const next = await setup(store);
  expect(next.upload.state.pendingSeconds).toBe(0.08);
  expect(new DataView(data(next.socket)[0]).getUint32(4)).toBe(0);
  next.upload.close();
});
it("拒绝越界确认，关闭清理发送定时器", async () => {
  const { upload, socket, store } = await setup();
  upload.push(packet());
  await upload.settled();
  await expect(upload.acknowledge(4, 6400)).rejects.toThrow();
  expect(store.state.frames).toHaveLength(1);
  socket.bufferedAmount = 40000;
  upload.push(packet());
  await upload.settled();
  upload.close();
  vi.advanceTimersByTime(1000);
  expect(vi.getTimerCount()).toBe(0);
});

it("暂停回调同步加入边界时，本地保存序号仍连续有序", async () => {
  const store = new Store();
  let upload!: VoiceUpload;
  let paused = false;
  upload = new VoiceUpload(
    () => null,
    (state) => {
      if (state.paused && !paused) {
        paused = true;
        upload.boundary();
      }
    },
    vi.fn(),
    { job: "reentrant-job", stream: "stream", store },
  );
  await upload.ready;
  for (let i = 0; i < 749; i++) upload.push(packet());
  await upload.settled();
  expect(store.state.frames.map((f) => f.sequence)).toEqual(
    Array.from({ length: 750 }, (_, i) => i),
  );
  upload.close();
});

it("快速关闭再恢复时，先完成旧实例本地写入，再接管录音", async () => {
  const store = new Store();
  const opened = vi.spyOn(store, "open");
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const original = store.put.bind(store);
  store.put = async (job, frame) => {
    await gate;
    return original(job, frame);
  };
  const old = new VoiceUpload(() => null, vi.fn(), vi.fn(), {
    job: "handoff-job",
    stream: "stream",
    store,
  });
  await old.ready;
  old.push(packet());
  old.close();
  const fresh = new VoiceUpload(() => null, vi.fn(), vi.fn(), {
    job: "handoff-job",
    stream: "new-stream",
    store,
  });
  await Promise.resolve();
  await Promise.resolve();
  expect(opened).toHaveBeenCalledTimes(1);
  release();
  await fresh.ready;
  expect(fresh.state.pendingSeconds).toBe(0.08);
  fresh.close();
});

it("连续三次关闭恢复时，中间未完成初始化的实例也必须结算后交接", async () => {
  const store = new Store();
  const opened = vi.spyOn(store, "open");
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const put = store.put.bind(store);
  store.put = async (job, frame) => {
    await gate;
    return put(job, frame);
  };
  const options = { job: "three-handoffs", stream: "stream", store };
  const a = new VoiceUpload(() => null, vi.fn(), vi.fn(), options);
  await a.ready;
  a.push(packet());
  a.close();
  const b = new VoiceUpload(() => null, vi.fn(), vi.fn(), options);
  b.close();
  const c = new VoiceUpload(() => null, vi.fn(), vi.fn(), options);
  for (let i = 0; i < 6; i++) await Promise.resolve();
  expect(opened).toHaveBeenCalledTimes(1);
  release();
  await c.ready;
  c.push(packet());
  await c.settled();
  expect(c.state.pendingSeconds).toBe(0.16);
  c.close();
});
