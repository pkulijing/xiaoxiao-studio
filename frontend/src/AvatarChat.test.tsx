import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ChatComposer, ChatPanel } from "./AvatarChat";
import type { Job } from "./api";

const initial: Job = {
  id: "session-one",
  workflow: "avatar_chat",
  status: "running",
  chat_phase: "ready",
  chat_revision: 1,
  chat_turns: [],
  prompt: "数字人对话",
  seed: 42,
  created_at: "2026-11-15",
  error: null,
  inputs: [],
  outputs: [],
};
let current = initial;
let posts: { url: string; body: unknown }[];

beforeEach(() => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  current = structuredClone(initial);
  posts = [];
  vi.stubGlobal("isSecureContext", false);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url, options) => {
      const address = String(url);
      if (options?.method === "POST") {
        posts.push({
          url: address,
          body: options.body ? JSON.parse(options.body as string) : null,
        });
        if (address.endsWith("/turns"))
          current = {
            ...current,
            chat_revision: 2,
            chat_phase: "replying",
            chat_turns: [
              {
                id: "turn-one",
                user: "你好",
                reply: "你好呀",
                status: "running",
                chunks: [],
                error: null,
              },
            ],
          };
      }
      return new Response(JSON.stringify(current));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
});

it("shows the configured website entry and submits one session", () => {
  const submit = vi.fn(async () => {});
  render(
    <ChatComposer
      disabled={false}
      image={{ id: "face", name: "face.png", width: 512, height: 512, deleted: false }}
      imageInput={<p>人物选择</p>}
      onSubmit={submit}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "准备数字人对话" }));
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({ workflow: "avatar_chat", target_id: "face" }),
  );
});

it("sends text, exposes interruption and keeps insecure recording unavailable", async () => {
  render(<ChatPanel job={initial} csrf="fixture-token" />);
  await screen.findByText("可以提问");
  expect(screen.getByRole("button", { name: "开始短句录音" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("输入问题或修正识别文字"), { target: { value: "你好" } });
  fireEvent.click(screen.getByRole("button", { name: "发送问题" }));
  await screen.findByRole("button", { name: "打断当前回答" });
  expect(posts[0].url).toBe("/api/avatar-chats/session-one/turns");
  fireEvent.click(screen.getByRole("button", { name: "打断当前回答" }));
  await waitFor(() => expect(posts.at(-1)?.url).toContain("/interrupt"));
  expect(screen.queryByLabelText("数字人回答播放")).not.toBeInTheDocument();
});

it("releases a microphone granted after the component was unmounted", async () => {
  vi.stubGlobal("isSecureContext", true);
  const stop = vi.fn();
  let resolve: (value: MediaStream) => void = () => {};
  const permission = new Promise<MediaStream>((done) => {
    resolve = done;
  });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn(() => permission) },
  });
  vi.stubGlobal("MediaRecorder", class {});
  const view = render(<ChatPanel job={initial} csrf="fixture-token" />);
  fireEvent.click(await screen.findByRole("button", { name: "开始短句录音" }));
  view.unmount();
  await act(async () => resolve({ getTracks: () => [{ stop }] } as unknown as MediaStream));
  expect(stop).toHaveBeenCalledTimes(1);
});

it("does not start recording if permission arrives while the end request is pending", async () => {
  vi.stubGlobal("isSecureContext", true);
  const stop = vi.fn();
  const start = vi.fn();
  let resolve: (value: MediaStream) => void = () => {};
  const permission = new Promise<MediaStream>((done) => {
    resolve = done;
  });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn(() => permission) },
  });
  vi.stubGlobal(
    "MediaRecorder",
    class {
      static isTypeSupported() {
        return false;
      }
      state = "inactive";
      start = start;
      stop() {}
    },
  );
  const original = fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn((url, options) =>
      String(url).endsWith("/end") ? new Promise(() => {}) : original(url, options),
    ),
  );
  render(<ChatPanel job={initial} csrf="fixture-token" />);
  fireEvent.click(await screen.findByRole("button", { name: "开始短句录音" }));
  fireEvent.click(screen.getByRole("button", { name: "结束会话并释放显卡" }));
  await act(async () => resolve({ getTracks: () => [{ stop }] } as unknown as MediaStream));
  expect(start).not.toHaveBeenCalled();
  expect(stop).toHaveBeenCalledTimes(1);
});
