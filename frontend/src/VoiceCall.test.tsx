import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Job } from "./api";
import { VoiceCall, VoiceCallHistory } from "./VoiceCall";
import type { StoredInput } from "./voiceInputStore";

const audio = vi.hoisted(() => ({
  captureStart: vi.fn(async () => {}),
  captureClose: vi.fn(),
  mute: vi.fn(),
  unlock: vi.fn(async () => {}),
  begin: vi.fn(),
  push: vi.fn(),
  stop: vi.fn(),
  close: vi.fn(),
  stored: [] as { flags: number; pcm: ArrayBuffer }[],
  packet: null as ((data: ArrayBuffer) => void) | null,
}));
vi.mock("./voiceInputStore", () => ({
  IndexedVoiceInputStore: class {
    value!: StoredInput;
    async open(_job: string, stream: string) {
      this.value = { stream, next: 0, acknowledged: -1, samples: 0, frames: [] };
      return this.value;
    }
    async put(_job: string, frame: { flags: number; pcm: ArrayBuffer }) {
      audio.stored.push(frame);
    }
    async acknowledge() {}
  },
}));
vi.mock("./voiceCapture", () => ({
  VoiceCapture: class {
    constructor(callback: (data: ArrayBuffer) => void) {
      audio.packet = callback;
    }
    start = audio.captureStart;
    close = audio.captureClose;
    mute = audio.mute;
    flush = vi.fn();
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
    const config = JSON.parse(this.send.mock.calls[0]?.[0]);
    if (config)
      this.message({ type: "input_state", stream: config.audio_stream, sequence: -1, samples: 0 });
  }
  message(value: unknown) {
    this.onmessage?.({ data: JSON.stringify(value) });
  }
}
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  Socket.instances = [];
  audio.stored = [];
  vi.stubGlobal("WebSocket", Socket);
  vi.stubGlobal("AudioContext", vi.fn());
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn() },
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

it("开发模式的新通话首帧携带来源", async () => {
  sessionStorage.setItem("minimax.origin", "development");
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  act(() => Socket.instances[0].open());
  expect(JSON.parse(Socket.instances[0].send.mock.calls[0][0])).toMatchObject({
    type: "start",
    origin: "development",
    audio_format: "mp3",
  });
});

it("页面卸载仅detach并关闭采音，显式挂断仍发送end", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  unmount();
  expect(JSON.parse(socket.send.mock.calls.at(-1)?.[0])).toMatchObject({ type: "detach" });
  expect(audio.captureClose).toHaveBeenCalledOnce();
});

it("刷新后从已保存作业恢复记录，继续时只发送resume而不覆盖原配置", async () => {
  const job = {
    id: "saved-call",
    workflow: "voice_chat",
    status: "paused",
    voice_state: "cold",
    persona: "原人物设定",
    prompt: "语音通话",
    seed: 0,
    created_at: "2026-11-16",
    error: null,
    inputs: [],
    outputs: [],
    chat_turns: [
      {
        id: "old-turn",
        user: "我叫小明",
        reply: "你好小明",
        status: "completed",
        error: null,
        chunks: [],
      },
    ],
  };
  localStorage.setItem("voice-call-last-id", "saved-call");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(job))),
  );
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await screen.findByRole("button", { name: "继续通话" });
  expect(screen.getByText("我叫小明")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "继续通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({
    type: "resume",
    id: "saved-call",
    csrf: "csrf",
  });
});

it("恢复记录的迟到GET不能覆盖已经新建的通话", async () => {
  localStorage.setItem("voice-call-last-id", "old-call");
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  act(() => Socket.instances[0].open());
  await act(async () =>
    finish(
      new Response(
        JSON.stringify({
          id: "old-call",
          workflow: "voice_chat",
          status: "paused",
          inputs: [],
          outputs: [],
          chat_turns: [{ id: "old", user: "旧记录不应覆盖新通话", reply: "", status: "completed" }],
        }),
      ),
    ),
  );
  expect(screen.queryByText("旧记录不应覆盖新通话")).not.toBeInTheDocument();
});

it("图片Agent上传角色图，发起配置并在新语音轮次中接收旧轮图片结果", async () => {
  const avatar = {
    id: "avatar",
    name: "角色.png",
    width: 768,
    height: 1024,
    deleted: false,
    media_type: "image/png",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(avatar))),
  );
  const updated = vi.fn();
  render(<VoiceCall csrf="csrf" disabled={false} onJob={updated} />);
  await userEvent.click(screen.getByLabelText("图片Agent模式"));
  expect(screen.getByRole("button", { name: "开始语音通话" })).toBeDisabled();
  await userEvent.upload(
    screen.getByLabelText("上传角色初始图"),
    new File(["png"], "角色.png", { type: "image/png" }),
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "开始语音通话" })).not.toBeDisabled(),
  );
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({
    image_agent: true,
    avatar_id: "avatar",
  });
  act(() => {
    socket.message({ type: "speech_start", turn_id: "new-turn" });
    socket.message({
      type: "job",
      job: {
        id: "call",
        image_agent: true,
        avatar_id: "avatar",
        inputs: [avatar],
        outputs: [{ ...avatar, id: "picture" }],
        image_tasks: [
          {
            id: "task",
            turn_id: "old-turn",
            prompt: "蓝毛衣",
            status: "completed",
            file_id: "picture",
          },
        ],
      },
    });
  });
  expect(screen.getByRole("link", { name: "下载角色图片" })).toHaveAttribute(
    "href",
    "/api/files/picture?download=true",
  );
  expect(screen.getByAltText("蓝毛衣")).toHaveAttribute("src", "/api/files/picture");
});

it("图片Agent历史显示初始图、失败状态和可下载的完成结果", () => {
  const job = {
    id: "call",
    image_agent: true,
    avatar_id: "avatar",
    inputs: [{ id: "avatar", deleted: false }],
    outputs: [{ id: "result", deleted: false }],
    image_tasks: [
      { id: "one", prompt: "蓝毛衣", status: "completed", file_id: "result" },
      { id: "two", prompt: "海边", status: "failed", error: "图片超时" },
    ],
    chat_turns: [],
  } as unknown as Job;
  render(<VoiceCallHistory job={job} />);
  expect(screen.getByAltText("本次角色初始图")).toBeInTheDocument();
  expect(screen.getByText("图片超时")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "下载角色图片" })).toBeInTheDocument();
});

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
  await waitFor(() => expect(socket.send).toHaveBeenLastCalledWith(expect.any(ArrayBuffer)));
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
  await waitFor(() =>
    expect(new DataView(socket.send.mock.calls.at(-1)?.[0]).getUint32(8)).toBe(1),
  );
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

it("显示当前轮语气，忽略旧轮迟到语气，历史保留每轮独立语气", async () => {
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => {
    socket.open();
    socket.message({ type: "speech_start", turn_id: "one" });
    socket.message({ type: "transcript", turn_id: "one", text: "好消息" });
    socket.message({ type: "delivery", turn_id: "one", instruction: "开心，轻快。" });
    socket.message({ type: "text", turn_id: "one", text: "真好呀。" });
    socket.message({ type: "speech_start", turn_id: "two" });
    socket.message({ type: "transcript", turn_id: "two", text: "说正事" });
    socket.message({ type: "delivery", turn_id: "two", instruction: "认真，平稳。" });
    socket.message({ type: "delivery", turn_id: "one", instruction: "迟到指令" });
  });
  expect(screen.getByText("本轮语气：开心，轻快。")).toBeInTheDocument();
  expect(screen.getByText("本轮语气：认真，平稳。")).toBeInTheDocument();
  expect(screen.queryByText(/迟到指令/)).not.toBeInTheDocument();
});

it("历史展示保存的语气并兼容没有语气字段的旧通话", () => {
  const job = {
    id: "call",
    inputs: [],
    outputs: [],
    chat_turns: [
      { id: "one", user: "旧问题", reply: "旧回答", status: "completed", chunks: [] },
      {
        id: "two",
        user: "新问题",
        reply: "新回答",
        status: "completed",
        chunks: [],
        voice_instruction: "轻声，温柔。",
      },
    ],
  } as unknown as Job;
  render(<VoiceCallHistory job={job} />);
  expect(screen.getByText("旧回答")).toBeInTheDocument();
  expect(screen.getByText("本轮语气：轻声，温柔。")).toBeInTheDocument();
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

it("断线保留录音并显示重连状态，卸载清理连接与重连任务", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => {
    socket.open();
    socket.message({ type: "phase", phase: "ready" });
    socket.onclose?.();
  });
  expect(audio.captureClose).not.toHaveBeenCalled();
  expect(screen.getByText(/网络连接中断/)).toBeInTheDocument();
  unmount();
  expect(audio.captureClose).toHaveBeenCalledOnce();
});

it("发送积压不结束通话，网络恢复后继续采音；挂断清理待发送任务", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => {
    socket.open();
    socket.message({ type: "phase", phase: "ready" });
    socket.bufferedAmount = 130000;
    audio.packet?.(new ArrayBuffer(2560));
  });
  expect(audio.captureClose).not.toHaveBeenCalled();
  expect(socket.close).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "挂断" })).toBeInTheDocument();
  act(() => {
    socket.bufferedAmount = 0;
  });
  await waitFor(() => expect(socket.send).toHaveBeenLastCalledWith(expect.any(ArrayBuffer)));
  unmount();
  expect(audio.captureClose).toHaveBeenCalledOnce();
});

it("恢复待回答语音时同步当前轮次和回答保护状态", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => {
    socket.open();
    socket.message({ type: "phase", phase: "ready" });
    socket.message({ type: "input_focus", turn_id: "restored", generating: true });
    audio.packet?.(new ArrayBuffer(2560));
  });
  await waitFor(() => expect(socket.send).toHaveBeenLastCalledWith(expect.any(ArrayBuffer)));
  expect(new DataView(socket.send.mock.calls.at(-1)?.[0]).getUint32(8)).toBe(2);
  expect(audio.begin).toHaveBeenCalledWith("restored");
  unmount();
});

it("诊断写入失败即时显示并跨后续job更新保留轮次警告", async () => {
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  const id = JSON.parse(socket.send.mock.calls[0][0]).id;
  const job = {
    id,
    status: "running",
    outputs: [],
    inputs: [],
    chat_turns: [{ id: "turn", user: "画图", reply: "好", chunks: [] }],
  };
  act(() => socket.message({ type: "job", job }));
  act(() => socket.message({ type: "diagnostic_error", turn_id: "turn", message: "诊断存储失败" }));
  expect(screen.getByText("诊断采集失败：诊断存储失败")).toBeInTheDocument();
  act(() => {
    socket.message({ type: "speech_start", turn_id: "next" });
    socket.message({ type: "job", job: { ...job, chat_revision: 1 } });
  });
  expect(screen.getByText("诊断采集失败：诊断存储失败")).toBeInTheDocument();
});

it("仅删除生成文件后保留诊断查看入口，整对话删除后隐藏", () => {
  const job = {
    id: "files-only",
    workflow: "voice_chat",
    status: "deleted",
    cleanup_requested: true,
    hidden: false,
    delete_outputs_pending: false,
    inputs: [],
    outputs: [],
    chat_turns: [],
  } as unknown as Job;
  const { rerender } = render(<VoiceCallHistory job={job} />);
  expect(screen.getByRole("button", { name: "调用诊断" })).toBeInTheDocument();
  rerender(<VoiceCallHistory job={{ ...job, hidden: true }} />);
  expect(screen.queryByRole("button", { name: "调用诊断" })).not.toBeInTheDocument();
});

it("碎碎念只给主题就开始，不依赖麦克风，并支持暂停继续", async () => {
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
  vi.stubGlobal("isSecureContext", false);
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.selectOptions(screen.getByLabelText("通话模式"), "ramble");
  await userEvent.type(screen.getByLabelText("碎碎念主题"), "下雨天不想上班");
  await userEvent.click(screen.getByRole("button", { name: "开始碎碎念" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({
    conversation_mode: "ramble",
    topic: "下雨天不想上班",
    image_agent: false,
  });
  expect(audio.captureStart).not.toHaveBeenCalled();
  act(() => socket.message({ type: "phase", phase: "ready" }));
  expect(socket.send).toHaveBeenCalledWith(JSON.stringify({ type: "ramble_ready", control_id: 0 }));
  await userEvent.click(screen.getByRole("button", { name: "暂停碎碎念" }));
  expect(audio.stop).toHaveBeenCalled();
  expect(socket.send).toHaveBeenCalledWith(JSON.stringify({ type: "ramble_pause", control_id: 1 }));
  act(() => socket.message({ type: "ramble_state", paused: true, control_id: 1 }));
  await userEvent.click(screen.getByRole("button", { name: "继续碎碎念" }));
  expect(socket.send).toHaveBeenCalledWith(
    JSON.stringify({ type: "ramble_continue", control_id: 2 }),
  );
});

it("碎碎念页面退出不制造录音边界包", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.selectOptions(screen.getByLabelText("通话模式"), "ramble");
  await userEvent.type(screen.getByLabelText("碎碎念主题"), "雨天");
  await userEvent.click(screen.getByRole("button", { name: "开始碎碎念" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  act(() => socket.message({ type: "phase", phase: "ready" }));
  unmount();
  await act(async () => {});
  expect(audio.stored).toHaveLength(0);
});

it("普通语音通话断线期间仍然暂存采音", async () => {
  const { unmount } = render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  act(() => socket.message({ type: "phase", phase: "ready" }));
  await act(async () => audio.packet?.(new ArrayBuffer(3200)));
  expect(audio.stored).toHaveLength(1);
  act(() => {
    socket.readyState = 3;
    socket.onclose?.();
  });
  await act(async () => audio.packet?.(new ArrayBuffer(3200)));
  expect(audio.stored).toHaveLength(2);
  unmount();
});

it("迟到的就绪确认不能覆盖刚执行的碎碎念暂停", async () => {
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.selectOptions(screen.getByLabelText("通话模式"), "ramble");
  await userEvent.type(screen.getByLabelText("碎碎念主题"), "雨天");
  await userEvent.click(screen.getByRole("button", { name: "开始碎碎念" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  act(() => socket.message({ type: "phase", phase: "ready" }));
  await userEvent.click(screen.getByRole("button", { name: "暂停碎碎念" }));
  audio.begin.mockClear();
  act(() => {
    socket.message({ type: "ramble_state", paused: false, control_id: 0 });
    socket.message({ type: "speech_start", turn_id: "stale", automatic: true });
    socket.message({
      type: "audio",
      turn_id: "stale",
      pcm: "AAAA",
      sample_rate: 24000,
      sequence: 0,
    });
  });
  expect(screen.getByRole("button", { name: "继续碎碎念" })).toBeInTheDocument();
  expect(audio.begin).not.toHaveBeenCalled();
  expect(audio.push).not.toHaveBeenCalled();
});

it("等待碎碎念控制确认时不重复发送继续", async () => {
  render(<VoiceCall csrf="csrf" disabled={false} onJob={vi.fn()} />);
  await userEvent.selectOptions(screen.getByLabelText("通话模式"), "ramble");
  await userEvent.type(screen.getByLabelText("碎碎念主题"), "雨天");
  await userEvent.click(screen.getByRole("button", { name: "开始碎碎念" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  const socket = Socket.instances[0];
  act(() => socket.open());
  act(() => socket.message({ type: "phase", phase: "ready" }));
  await userEvent.click(screen.getByRole("button", { name: "暂停碎碎念" }));
  act(() => socket.message({ type: "ramble_state", paused: true, control_id: 1 }));
  await userEvent.dblClick(screen.getByRole("button", { name: "继续碎碎念" }));
  expect(
    socket.send.mock.calls.filter(
      ([raw]) => typeof raw === "string" && JSON.parse(raw).type === "ramble_continue",
    ),
  ).toHaveLength(1);
});

it("新通话按用户选择保存WAV", async () => {
  render(<VoiceCall csrf="csrf" audioFormat="wav" disabled={false} onJob={vi.fn()} />);
  await userEvent.click(screen.getByRole("button", { name: "开始语音通话" }));
  await waitFor(() => expect(Socket.instances).toHaveLength(1));
  act(() => Socket.instances[0].open());
  expect(JSON.parse(Socket.instances[0].send.mock.calls[0][0])).toMatchObject({
    type: "start",
    audio_format: "wav",
  });
});
