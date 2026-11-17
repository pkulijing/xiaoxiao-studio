import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { MusicComposer } from "./MusicComposer";

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ available: true, model: "ACE-Step 1.5 XL-SFT" }),
    }),
  );
});

it("submits song settings and drops hidden lyrics in instrumental mode", async () => {
  const onSubmit = vi.fn().mockResolvedValue(undefined);
  render(<MusicComposer disabled={false} onSubmit={onSubmit} />);
  const submit = await screen.findByRole("button", { name: "生成音乐" });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.change(screen.getByLabelText("音乐风格"), { target: { value: "warm acoustic pop" } });
  fireEvent.change(screen.getByLabelText("歌词"), { target: { value: "[Verse]\n我的歌" } });
  fireEvent.click(submit);
  await waitFor(() => expect(onSubmit).toHaveBeenCalled());
  expect(onSubmit.mock.calls[0][0]).toMatchObject({
    workflow: "music",
    music_mode: "song",
    music_seconds: 60,
    lyrics: "[Verse]\n我的歌",
    seed: null,
  });
  fireEvent.click(screen.getByRole("button", { name: "纯音乐" }));
  fireEvent.click(submit);
  expect(onSubmit.mock.calls[1][0]).toMatchObject({ music_mode: "instrumental", lyrics: "" });
  fireEvent.click(screen.getByRole("button", { name: "歌曲" }));
  expect(screen.getByLabelText("歌词")).toHaveValue("[Verse]\n我的歌");
});

it("shows unavailable backend and prevents submission", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ available: false, reason: "权重未准备" }),
    }),
  );
  render(<MusicComposer disabled={false} onSubmit={vi.fn()} />);
  expect(await screen.findByText("权重未准备")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "生成音乐" })).toBeDisabled();
});
