import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ChatComposer, ChatPanel } from "./AvatarChat";
import type { ImageFile, Job } from "./api";
import { ChatVoiceReference } from "./ChatVoiceReference";

const voice: ImageFile = {
  id: "voice-a",
  name: "已有生成语音.wav",
  width: 0,
  height: 0,
  deleted: false,
  duration: 8,
  media_type: "audio/wav",
};
vi.mock("./Assets", () => ({
  Assets: ({ onSelect }: { onSelect: (v: ImageFile) => void }) => (
    <button type="button" onClick={() => onSelect(voice)}>
      选择已有声音
    </button>
  ),
}));
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
it("selects an existing asset, keeps separate drafts, and submits persona and exact reference", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ text: "你好，这是我的声音。" }))),
  );
  const submit = vi.fn(async () => {});
  const props = {
    disabled: false,
    image: { id: "face", name: "face.png", width: 512, height: 512, deleted: false },
    imageInput: null,
    onSubmit: submit,
  };
  const view = render(<ChatComposer {...props} />);
  fireEvent.change(screen.getByLabelText("人物设定 Prompt"), {
    target: { value: "你叫林夏，是我的朋友。" },
  });
  fireEvent.change(screen.getByLabelText("声音来源"), { target: { value: "reference" } });
  expect(screen.getByRole("button", { name: "准备数字人对话" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "从资产库选择聊天参考音" }));
  fireEvent.click(screen.getByRole("button", { name: "选择已有声音" }));
  await waitFor(() =>
    expect(screen.getByLabelText("参考音实际文字")).toHaveValue("你好，这是我的声音。"),
  );
  fireEvent.change(screen.getByLabelText("声音来源"), { target: { value: "description" } });
  expect(screen.getByLabelText("聊天音色描述")).toHaveValue(
    "温柔清晰的成年女性，普通话，自然聊天语气。",
  );
  fireEvent.change(screen.getByLabelText("声音来源"), { target: { value: "reference" } });
  expect(screen.getByLabelText("声音表达补充（可选）")).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "准备数字人对话" }));
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      persona: "你叫林夏，是我的朋友。",
      voice_mode: "reference",
      reference_id: "voice-a",
      reference_text: "你好，这是我的声音。",
      instruct: "",
    }),
  );
  view.unmount();
  render(<ChatComposer {...props} />);
  expect(screen.getByLabelText("人物设定 Prompt")).toHaveValue("你叫林夏，是我的朋友。");
  expect(screen.getByLabelText("参考音实际文字")).toHaveValue("你好，这是我的声音。");
});
it("does not replace manual transcription or accept a late result for a different asset", async () => {
  const resolve: ((r: Response) => void)[] = [];
  const signals: AbortSignal[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((_url, options) => {
      signals.push(options.signal);
      return new Promise<Response>((r) => resolve.push(r));
    }),
  );
  const onText = vi.fn();
  const props = {
    csrf: null,
    disabled: false,
    reference: voice,
    text: "",
    onText,
    onSelect: vi.fn(),
  };
  const view = render(<ChatVoiceReference {...props} />);
  view.rerender(<ChatVoiceReference {...props} text="手工改正" />);
  await act(async () => resolve[0](new Response(JSON.stringify({ text: "旧识别" }))));
  expect(onText).not.toHaveBeenCalled();
  view.rerender(<ChatVoiceReference {...props} reference={{ ...voice, id: "voice-b" }} />);
  view.rerender(<ChatVoiceReference {...props} reference={{ ...voice, id: "voice-c" }} />);
  expect(signals[1].aborted).toBe(true);
  await act(async () => resolve[1](new Response(JSON.stringify({ text: "迟到识别" }))));
  expect(onText).not.toHaveBeenCalled();
  view.unmount();
  expect(signals[2].aborted).toBe(true);
});
it("rejects long assets without silently changing voice mode", () => {
  render(
    <ChatVoiceReference
      csrf={null}
      disabled={false}
      reference={{ ...voice, duration: 90 }}
      text="长音频"
      onText={vi.fn()}
      onSelect={vi.fn()}
    />,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("超出0.3–30秒");
});
it("shows historical sessions without inventing a persona", () => {
  const job = {
    id: "old",
    status: "completed",
    workflow: "avatar_chat",
    chat_phase: "ended",
    chat_turns: [],
    chat_revision: 1,
    inputs: [],
    outputs: [],
  } as unknown as Job;
  render(<ChatPanel job={job} csrf={null} />);
  expect(screen.getByText(/历史会话未配置人物设定/)).toBeInTheDocument();
});
