import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { VoiceCall } from "./VoiceCall";

const audio = vi.hoisted(() => ({
  captureStart: vi.fn(async () => {}),
  captureClose: vi.fn(),
  mute: vi.fn(),
  unlock: vi.fn(async () => {}),
  begin: vi.fn(),
  push: vi.fn(),
  stop: vi.fn(),
  close: vi.fn(),
  packet: null as ((data: ArrayBuffer) => void) | null,
}));
vi.mock("./voiceCapture", () => ({
  VoiceCapture: class {
    constructor(callback: (data: ArrayBuffer) => void) {
      audio.packet = callback;
    }
    start = audio.captureStart;
    close = audio.captureClose;
    mute = audio.mute;
  },
}));
vi.mock("./voicePlayback", () => ({
  VoicePlayback: class {
    unlock = audio.unlock;
    begin = audio.begin;
    push = audio.push;
    stop = audio.stop;
    close = audio.close;
    get playing() {
      return false;
    }
  },
}));
class Socket {
  static instances: Socket[] = [];
  readyState = 0;
  bufferedAmount = 0;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  send = vi.fn();
  close = vi.fn(() => {
    this.readyState = 3;
  });
  constructor(public url: string) {
    Socket.instances.push(this);
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  message(value: unknown) {
    this.onmessage?.({ data: JSON.stringify(value) });
  }
}
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  Socket.instances = [];
  vi.stubGlobal("WebSocket", Socket);
  vi.stubGlobal("AudioContext", vi.fn());
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn() },
  });
});
afterEach(() => vi.unstubAllGlobals());

it("开始后自动上传采音，收到新话语立即清播，丢弃旧轮迟到音频", async () => {
  const updated = vi.fn();
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={updated} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({
    type: "start",
    csrf: "csrf",
    voice_mode: "description",
  });
  act(() => {
    socket.message({ type: "phase", phase: "ready" });
    audio.packet?.(new ArrayBuffer(2560));
  });
  expect(socket.send).toHaveBeenLastCalledWith(expect.any(ArrayBuffer));
  act(() => {
    socket.message({ type: "speech_start", turn_id: "first" });
    socket.message({ type: "transcript", turn_id: "first", text: "你好" });
    socket.message({ type: "text", turn_id: "first", text: "你好呀" });
    socket.message({ type: "speech_start", turn_id: "second" });
    socket.message({
      type: "audio",
      turn_id: "first",
      sequence: 0,
      sample_rate: 24000,
      pcm: "AAA=",
    });
    socket.message({
      type: "audio",
      turn_id: "second",
      sequence: 0,
      sample_rate: 24000,
      pcm: "AAA=",
    });
  });
  expect(audio.begin.mock.calls).toEqual([["first"], ["second"]]);
  expect(audio.push).toHaveBeenCalledOnce();
  expect(screen.getByText("你好呀")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "静音麦克风" }));
  expect(audio.mute).toHaveBeenCalledWith(true);
  expect(socket.send).toHaveBeenLastCalledWith(JSON.stringify({ type: "mute", muted: true }));
  unmount();
  expect(audio.captureClose).toHaveBeenCalledOnce();
  expect(audio.close).toHaveBeenCalledOnce();
  expect(socket.close).toHaveBeenCalledOnce();
});

it("麦克风授权迟到后不创建连接，断线释放声音与录音", async () => {
  let finish!: () => void;
  audio.captureStart.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(audio.captureStart).toHaveBeenCalled());
  await userEvent.click(screen.getByRole("button", { name: "挂断" }));
  await act(async () => finish());
  expect(Socket.instances).toHaveLength(0);
  expect(audio.captureClose).toHaveBeenCalledOnce();
  unmount();
});

it("不安全上下文明确显示麦克风前提", () => {
  vi.stubGlobal("isSecureContext", false);
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  expect(screen.getByRole("button", { name: "开始语音通话" })).toBeDisabled();
  expect(screen.getByText(/麦克风需要 HTTPS/)).toBeInTheDocument();
});

it("挂断后迟到的权限拒绝不会把已结束改成连接失败", async () => {
  let reject!: (reason: Error) => void;
  audio.captureStart.mockImplementationOnce(
    () =>
      new Promise<void>((_resolve, fail) => {
        reject = fail;
      }),
  );
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(audio.captureStart).toHaveBeenCalled());
  await userEvent.click(screen.getByRole("button", { name: "挂断" }));
  await act(async () => reject(new Error("denied")));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByText("通话已结束")).toBeInTheDocument();
});

it("断线会释放麦克风和声音，不自动新建连接", async () => {
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => {
    socket.open();
    socket.message({ type: "phase", phase: "ready" });
    socket.onclose?.();
  });
  expect(audio.captureClose).toHaveBeenCalledOnce();
  expect(audio.close).toHaveBeenCalledOnce();
  expect(screen.getByRole("alert")).toHaveTextContent("未自动重发");
  expect(Socket.instances).toHaveLength(1);
});
