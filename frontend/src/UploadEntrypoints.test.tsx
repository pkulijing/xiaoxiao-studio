import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ChatPanel } from "./AvatarChat";
import type { Job } from "./api";
import { ChatVoiceReference } from "./ChatVoiceReference";
import { TestUploadXHR } from "./testUploadXHR";
import { CharacterImage } from "./VoiceImages";

afterEach(() => {
  vi.restoreAllMocks();
});
const job: Job = {
  id: "chat",
  workflow: "avatar_chat",
  status: "running",
  chat_phase: "ready",
  prompt: "test",
  seed: 1,
  created_at: "2026-11-17",
  error: null,
  inputs: [],
  outputs: [],
  chat_turns: [],
};
it.each(["声音参考", "角色初始图", "短录音"])(
  "%s 统一显示进度、可取消重试并在卸载后忽略旧结果",
  async (label) => {
    let finish: ((response: Response) => void) | undefined;
    let signal: AbortSignal | null | undefined;
    const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
      if (options?.method === "POST") {
        signal = options.signal;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }
      if (url === "/api/jobs/chat") return Response.json(job);
      throw new Error(String(url));
    });
    const onSelect = vi.fn();
    const onBusy = vi.fn();
    const view = render(
      label === "声音参考" ? (
        <ChatVoiceReference
          csrf="csrf"
          reference={null}
          text=""
          disabled={false}
          onSelect={onSelect}
          onText={vi.fn()}
        />
      ) : label === "角色初始图" ? (
        <CharacterImage
          csrf="csrf"
          image={null}
          disabled={false}
          onSelect={onSelect}
          onBusy={onBusy}
        />
      ) : (
        <ChatPanel job={job} csrf="csrf" />
      ),
    );
    const input = screen.getByLabelText(
      label === "短录音" ? "上传短录音（最多20秒）" : `上传${label}`,
      { selector: "input" },
    );
    const file =
      label === "角色初始图"
        ? new File(["png"], "character.png", { type: "image/png" })
        : new File(["wav"], "record.wav", { type: "audio/wav" });
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => expect(finish).toBeDefined());
    expect(screen.getByRole("progressbar", { name: `${label}上传进度` })).not.toHaveAttribute(
      "value",
    );
    act(() =>
      TestUploadXHR.latest.upload.onprogress?.({
        lengthComputable: true,
        loaded: 45,
        total: 100,
      } as ProgressEvent),
    );
    expect(screen.getByRole("progressbar", { name: `${label}上传进度` })).toHaveAttribute(
      "value",
      "45",
    );
    fireEvent.click(screen.getByRole("button", { name: "取消上传" }));
    await waitFor(() => expect(input).toBeEnabled());
    expect(signal?.aborted).toBe(true);
    await act(async () => finish?.(Response.json({ id: "late", duration: 6 })));
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { files: [file] } });
    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => finish?.(Response.json({ id: "late-again", duration: 6 })));
    expect(onSelect).not.toHaveBeenCalled();
    expect(api.mock.calls.some(([url]) => String(url).endsWith("/transcript"))).toBe(false);
    if (label === "角色初始图") expect(onBusy).toHaveBeenLastCalledWith(false);
  },
);
