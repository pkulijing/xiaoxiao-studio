import { expect, it, vi } from "vitest";
import { Pcm16Encoder, VoiceCapture } from "./voiceCapture";
import { VoicePlayback } from "./voicePlayback";

it("连续采样跨块重采样，输出有界80毫秒PCM16帧", () => {
  const encoder = new Pcm16Encoder(48000);
  const packets = [];
  for (let i = 0; i < 12; i++) packets.push(...encoder.feed(new Float32Array(1024).fill(0.5)));
  expect(packets.length).toBe(3);
  expect(packets.every((packet) => packet.byteLength === 2560)).toBe(true);
  expect(new DataView(packets[0]).getInt16(0, true)).toBe(16384);
});

it("申请麦克风期间停止，迟到的音轨立即释放且不建立音频节点", async () => {
  const stop = vi.fn();
  let resolve!: (stream: MediaStream) => void;
  const getUserMedia = vi.fn(
    () =>
      new Promise<MediaStream>((done) => {
        resolve = done;
      }),
  );
  const context = vi.fn();
  const capture = new VoiceCapture(vi.fn(), { getUserMedia, context });
  const starting = capture.start();
  capture.close();
  resolve({ getTracks: () => [{ stop }] } as unknown as MediaStream);
  await starting;
  expect(stop).toHaveBeenCalledOnce();
  expect(context).not.toHaveBeenCalled();
});

function audioContext() {
  const sources: Array<{
    start: ReturnType<typeof vi.fn>;
    stop: ReturnType<typeof vi.fn>;
    disconnect: ReturnType<typeof vi.fn>;
    onended: (() => void) | null;
    buffer: unknown;
    connect: ReturnType<typeof vi.fn>;
  }> = [];
  const context = {
    currentTime: 1,
    state: "running",
    destination: {},
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
    createBuffer: vi.fn((_channels: number, length: number, sampleRate: number) => ({
      duration: length / sampleRate,
      copyToChannel: vi.fn(),
    })),
    createBufferSource: vi.fn(() => {
      const source = {
        start: vi.fn(),
        stop: vi.fn(),
        disconnect: vi.fn(),
        onended: null as (() => void) | null,
        buffer: null as unknown,
        connect: vi.fn(),
      };
      sources.push(source);
      return source;
    }),
  };
  return { context, sources };
}
const pcm = btoa(String.fromCharCode(...new Uint8Array(4800)));

it("音频按样本时钟连续排队，打断清空并忽略旧轮迟到声音", async () => {
  const { context, sources } = audioContext();
  const played = vi.fn();
  const player = new VoicePlayback(played, () => context as unknown as AudioContext);
  await player.unlock();
  player.begin("a");
  player.push({ turn_id: "a", sequence: 0, sample_rate: 24000, pcm });
  player.push({ turn_id: "a", sequence: 1, sample_rate: 24000, pcm });
  expect(sources[0].start).toHaveBeenCalledWith(1.04);
  expect(sources[1].start).toHaveBeenCalledWith(1.1400000000000001);
  sources[0].onended?.();
  expect(played).toHaveBeenCalledWith("a", 2400);
  player.begin("b");
  expect(sources[1].stop).toHaveBeenCalledOnce();
  sources[1].onended?.();
  player.push({ turn_id: "a", sequence: 2, sample_rate: 24000, pcm });
  expect(sources).toHaveLength(2);
  expect(played).toHaveBeenCalledTimes(1);
  player.close();
  expect(context.close).toHaveBeenCalledOnce();
});

it("拒绝音频序号缺口", async () => {
  const { context } = audioContext();
  const player = new VoicePlayback(vi.fn(), () => context as unknown as AudioContext);
  await player.unlock();
  player.begin("a");
  expect(() => player.push({ turn_id: "a", sequence: 1, sample_rate: 24000, pcm })).toThrow("序号");
  player.close();
});

it("播放队列超过30秒时拒绝继续积压", async () => {
  const { context } = audioContext();
  const player = new VoicePlayback(vi.fn(), () => context as unknown as AudioContext);
  await player.unlock();
  player.begin("long");
  for (let i = 0; i < 299; i++)
    player.push({ turn_id: "long", sequence: i, sample_rate: 24000, pcm });
  expect(() => player.push({ turn_id: "long", sequence: 299, sample_rate: 24000, pcm })).toThrow(
    "缓冲",
  );
  player.close();
});

it("挂断发生在音频上下文恢复期间，关闭上下文且不创建录音节点", async () => {
  const stop = vi.fn();
  let resume!: () => void;
  const context = {
    resume: vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resume = resolve;
        }),
    ),
    close: vi.fn(async () => {}),
    createMediaStreamSource: vi.fn(),
  };
  const capture = new VoiceCapture(vi.fn(), {
    getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop }] }) as unknown as MediaStream),
    context: () => context as unknown as AudioContext,
  });
  const starting = capture.start();
  await Promise.resolve();
  capture.close();
  resume();
  await starting;
  expect(context.close).toHaveBeenCalledOnce();
  expect(stop).toHaveBeenCalledOnce();
  expect(context.createMediaStreamSource).not.toHaveBeenCalled();
});

for (const rate of [16000, 44100, 48000]) {
  it(`采样率${rate}跨任意块保持10秒样本数，尾块无丢失`, () => {
    const encoder = new Pcm16Encoder(rate);
    const packets: ArrayBuffer[] = [];
    for (let start = 0; start < rate * 10; start += 1024)
      packets.push(...encoder.feed(new Float32Array(Math.min(1024, rate * 10 - start)).fill(0.25)));
    const tail = encoder.flush();
    if (tail) packets.push(tail);
    expect(packets.reduce((n, p) => n + p.byteLength / 2, 0)).toBe(160000);
    expect(packets.every((p) => p.byteLength <= 2560)).toBe(true);
  });
}
