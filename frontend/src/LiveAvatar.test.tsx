import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ImageFile, Job } from "./api";
import { LiveAvatarComposer, LiveAvatarPlayer } from "./LiveAvatar";

const voice: ImageFile = {
  id: "voice-a",
  name: "我的声音.wav",
  width: 0,
  height: 0,
  deleted: false,
  duration: 8,
  media_type: "audio/wav",
};
vi.mock("./Assets", () => ({
  Assets: ({ onSelect }: { onSelect: (file: ImageFile) => void }) => (
    <>
      <button type="button" onClick={() => onSelect(voice)}>
        选择声音A
      </button>
      <button type="button" onClick={() => onSelect({ ...voice, id: "voice-b" })}>
        选择声音B
      </button>
      <button type="button" onClick={() => onSelect({ ...voice, duration: 31 })}>
        选择过长声音
      </button>
    </>
  ),
}));

const job: Job = {
  id: "live",
  workflow: "live_avatar",
  status: "running",
  prompt: "正文",
  seed: 42,
  created_at: "2026-11-15",
  error: null,
  inputs: [],
  outputs: [
    { id: "a", name: "a.mp4", width: 512, height: 512, deleted: false, media_type: "video/mp4" },
    { id: "b", name: "b.mp4", width: 512, height: 512, deleted: false, media_type: "video/mp4" },
  ],
  live_chunks: [
    { index: 0, file_id: "a", seconds: 2.88 },
    { index: 1, file_id: "b", seconds: 2.88 },
  ],
};
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
});

it("selects an existing voice, transcribes it with CSRF, and preserves separate voice drafts", async () => {
  const fetch = vi.fn(
    async (url: string, _options?: RequestInit) =>
      new Response(
        JSON.stringify(
          url.endsWith("/capabilities")
            ? { available: true, llm_available: false }
            : { text: "你好，这是参考声音。" },
        ),
      ),
  );
  vi.stubGlobal("fetch", fetch);
  const submit = vi.fn().mockResolvedValue(undefined);
  const props = {
    disabled: false,
    csrf: "csrf-fixture",
    image: { id: "face", name: "face.png", width: 512, height: 512, deleted: false },
    imageInput: null,
    onSubmit: submit,
  };
  const view = render(<LiveAvatarComposer {...props} />);
  fireEvent.change(screen.getByLabelText("口播正文"), {
    target: { value: "第一句话。第二句话。" },
  });
  const description = (screen.getByLabelText("口播音色描述") as HTMLTextAreaElement).value;
  fireEvent.change(screen.getByLabelText("口播声音来源"), { target: { value: "reference" } });
  expect(screen.getByRole("button", { name: "开始持续口播" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "从资产库选择口播参考音" }));
  fireEvent.click(screen.getByRole("button", { name: "选择声音A" }));
  await waitFor(() =>
    expect(screen.getByLabelText("参考音实际文字")).toHaveValue("你好，这是参考声音。"),
  );
  expect(screen.getByLabelText("口播参考音试听")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledWith(
    "/api/files/voice-a/transcript",
    expect.objectContaining({
      method: "POST",
    }),
  );
  const transcriptCall = fetch.mock.calls.find(([url]) => url.endsWith("/transcript"));
  expect(new Headers(transcriptCall?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf-fixture");
  fireEvent.change(screen.getByLabelText("口播声音来源"), { target: { value: "description" } });
  expect(screen.getByLabelText("口播音色描述")).toHaveValue(description);
  fireEvent.change(screen.getByLabelText("口播声音来源"), { target: { value: "reference" } });
  expect(screen.getByLabelText("口播表达补充（可选）")).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "开始持续口播" }));
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      voice_mode: "reference",
      reference_id: "voice-a",
      reference_text: "你好，这是参考声音。",
      instruct: "",
    }),
  );
  view.unmount();
  render(<LiveAvatarComposer {...props} />);
  expect(screen.getByLabelText("参考音实际文字")).toHaveValue("你好，这是参考声音。");
  fireEvent.click(screen.getByRole("button", { name: "移除口播参考音" }));
  expect(screen.getByLabelText("参考音实际文字")).toHaveValue("");
  expect(screen.getByRole("button", { name: "开始持续口播" })).toBeDisabled();
});

it("rejects invalid reference assets and keeps legacy text drafts usable", async () => {
  localStorage.setItem(
    "live-avatar-draft",
    JSON.stringify({ prompt: "旧正文。", instruct: "旧音色", source: "text", language: "Chinese" }),
  );
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ available: true, llm_available: false }))),
  );
  const submit = vi.fn().mockResolvedValue(undefined);
  render(
    <LiveAvatarComposer
      disabled={false}
      image={{ id: "face", name: "face.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={submit}
    />,
  );
  expect(screen.getByLabelText("口播音色描述")).toHaveValue("旧音色");
  await waitFor(() => expect(screen.getByRole("button", { name: "开始持续口播" })).toBeEnabled());
  fireEvent.change(screen.getByLabelText("口播声音来源"), { target: { value: "reference" } });
  fireEvent.click(screen.getByRole("button", { name: "从资产库选择口播参考音" }));
  fireEvent.click(screen.getByRole("button", { name: "选择过长声音" }));
  expect(screen.getByRole("alert")).toHaveTextContent("超出0.3–30秒");
  fireEvent.change(screen.getByLabelText("参考音实际文字"), { target: { value: "参考文字" } });
  expect(screen.getByRole("button", { name: "开始持续口播" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "从资产库选择口播参考音" }));
  fireEvent.click(screen.getByRole("button", { name: "选择声音B" }));
  expect(screen.getByLabelText("参考音实际文字")).toHaveValue("");
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("submits local text without requiring an LLM credential", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ available: true, llm_available: false }),
    }),
  );
  const submit = vi.fn().mockResolvedValue(undefined);
  render(
    <LiveAvatarComposer
      disabled={false}
      image={{ id: "face", name: "face.png", width: 512, height: 512, deleted: false }}
      imageInput={<span>输入人物</span>}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("口播正文"), {
    target: { value: "这是口播正文，我们持续生成声音和画面。" },
  });
  await waitFor(() => expect(screen.getByRole("button", { name: "开始持续口播" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "开始持续口播" }));
  expect(submit.mock.calls[0][0]).toMatchObject({
    workflow: "live_avatar",
    audio_model: "breeze2",
    live_source: "text",
    target_id: "face",
  });
});

it("shows the actual speech model and labels older Ming samples separately", () => {
  const { rerender } = render(<LiveAvatarPlayer job={job} onStop={vi.fn()} disabled={false} />);
  expect(screen.getByText(/Ming 3.0.*早期验证/)).toBeInTheDocument();
  rerender(
    <LiveAvatarPlayer job={{ ...job, audio_model: "breeze2" }} onStop={vi.fn()} disabled={false} />,
  );
  expect(screen.getByText(/Breeze TTS 2/)).toBeInTheDocument();
});

it("switches preloaded clips in order and waits when production runs out", async () => {
  const { rerender, unmount } = render(
    <LiveAvatarPlayer job={job} onStop={vi.fn()} disabled={false} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "开始连续播放" }));
  await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
  fireEvent.ended(screen.getByLabelText("连续口播画面"));
  expect(screen.getByLabelText("连续口播画面")).toHaveAttribute("src", "/api/files/b");
  fireEvent.ended(screen.getByLabelText("连续口播画面"));
  expect(screen.getByText(/等待新片段/)).toBeInTheDocument();
  rerender(
    <LiveAvatarPlayer job={{ ...job, status: "completed" }} onStop={vi.fn()} disabled={false} />,
  );
  expect(screen.getByText("播放结束")).toBeInTheDocument();
  unmount();
  expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
});

it("short completed output can play and cancellation remains explicit", async () => {
  const stop = vi.fn();
  const { rerender } = render(
    <LiveAvatarPlayer
      job={{ ...job, outputs: job.outputs.slice(0, 1), live_chunks: job.live_chunks?.slice(0, 1) }}
      onStop={stop}
      disabled={false}
    />,
  );
  expect(screen.getByRole("button", { name: "开始连续播放" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "停止生成口播" }));
  expect(stop).toHaveBeenCalledOnce();
  rerender(
    <LiveAvatarPlayer
      job={{
        ...job,
        status: "completed",
        outputs: job.outputs.slice(0, 1),
        live_chunks: job.live_chunks?.slice(0, 1),
      }}
      onStop={stop}
      disabled={false}
    />,
  );
  expect(screen.getByRole("button", { name: "开始连续播放" })).toBeEnabled();
});
