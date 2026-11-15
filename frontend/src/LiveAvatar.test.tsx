import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Job } from "./api";
import { LiveAvatarComposer, LiveAvatarPlayer } from "./LiveAvatar";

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
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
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
