import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { VoiceUpload } from "./voiceUpload";

beforeEach(() => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] }));
afterEach(() => vi.useRealTimers());
function setup() {
  const socket = { readyState: 1, bufferedAmount: 0, send: vi.fn() };
  const gap = vi.fn();
  const error = vi.fn();
  const upload = new VoiceUpload(() => socket, gap, error);
  return { socket, gap, error, upload };
}
const packet = () => new ArrayBuffer(2560);

it("正常80ms采音连续发送，长时间不丢帧", () => {
  const { socket, gap, upload } = setup();
  for (let i = 0; i < 1500; i++) {
    upload.push(packet());
    vi.advanceTimersByTime(80);
  }
  expect(socket.send).toHaveBeenCalledTimes(1500);
  expect(gap).not.toHaveBeenCalled();
  upload.close();
});

it("回调集中执行时有界排队并限速，丢弃片段先通知服务端重置收句", () => {
  const { socket, gap, error, upload } = setup();
  for (let i = 0; i < 100; i++) upload.push(packet());
  expect(
    socket.send.mock.calls.filter(([value]) => value instanceof ArrayBuffer).length,
  ).toBeLessThanOrEqual(2);
  vi.advanceTimersByTime(1000);
  const messages = socket.send.mock.calls.map(([value]) => value);
  expect(messages.filter((value) => value instanceof ArrayBuffer).length).toBeLessThanOrEqual(7);
  expect(messages).toContain(JSON.stringify({ type: "audio_gap" }));
  expect(gap).toHaveBeenCalled();
  expect(error).not.toHaveBeenCalled();
  upload.close();
});

it("网络堵塞数秒仍保留通话，恢复后只发送新鲜音频", () => {
  const { socket, upload, gap, error } = setup();
  socket.bufferedAmount = 130000;
  const old = packet();
  upload.push(old);
  vi.advanceTimersByTime(5000);
  expect(socket.send).not.toHaveBeenCalled();
  expect(gap).toHaveBeenCalled();
  socket.bufferedAmount = 0;
  const fresh = packet();
  upload.push(fresh);
  expect(socket.send.mock.calls.map(([value]) => value)).toEqual([
    JSON.stringify({ type: "audio_gap" }),
    fresh,
  ]);
  expect(error).not.toHaveBeenCalled();
  upload.close();
});

it("静音清掉待发音频；关闭取消定时器，不能迟到补发", () => {
  const { socket, upload } = setup();
  socket.bufferedAmount = 10000;
  upload.push(packet());
  upload.clear();
  socket.bufferedAmount = 0;
  vi.advanceTimersByTime(500);
  expect(socket.send).not.toHaveBeenCalled();
  socket.bufferedAmount = 10000;
  upload.push(packet());
  upload.close();
  socket.bufferedAmount = 0;
  vi.advanceTimersByTime(500);
  upload.push(packet());
  expect(socket.send).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

it("发送抛错只报告一次并停止定时器", () => {
  const { socket, upload, error } = setup();
  socket.send.mockImplementation(() => {
    throw new Error("socket closed");
  });
  upload.push(packet());
  vi.advanceTimersByTime(1000);
  expect(error).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});
