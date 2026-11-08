import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AudioComposer } from "./AudioComposer";
import type { AudioModel } from "./api";
import type { JobPayload } from "./storage";

const models: AudioModel[] = [
  {
    id: "ming3",
    label: "Ming 3",
    workflow: "tts",
    available: true,
    capabilities: { voice_design: true, instruct: true, languages: ["Chinese", "English"] },
  },
  {
    id: "breeze2",
    label: "Breeze 2",
    workflow: "tts",
    available: false,
    reason: "未安装权重",
    capabilities: { reference_audio: true, reference_text: true },
  },
  {
    id: "meanvc2",
    label: "MeanVC2",
    workflow: "voice_convert",
    available: true,
    capabilities: { reference_audio: true },
  },
];
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function setup() {
  const onSubmit = vi.fn(async (_payload: Omit<JobPayload, "id">) => {});
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (url === "/api/audio/models") return Response.json({ models });
    if (String(url).endsWith("/transcript")) return Response.json({ text: "自动参考台词" });
    if (url === "/api/files") {
      const file = (options?.body as FormData).get("file") as File;
      return Response.json({
        id: file.name,
        name: file.name,
        width: 0,
        height: 0,
        media_type: "audio/wav",
        deleted: false,
      });
    }
    throw new Error(String(url));
  });
  const result = render(
    <AudioComposer
      csrf="token"
      disabled={false}
      onSubmit={onSubmit}
      onChanged={() => {}}
      revision={0}
    />,
  );
  return { ...result, onSubmit, fetch };
}
it("模型能力控制声音描述，提交独立语音草稿，未就绪模型不可提交", async () => {
  const { onSubmit } = setup();
  await screen.findByLabelText("声音描述");
  expect(screen.getByLabelText("语音模型")).toHaveValue("ming3");
  expect(screen.getByText("请填写要朗读的台词。")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("台词"), "今天辛苦了。");
  expect(screen.getByRole("button", { name: "生成语音" })).toBeDisabled();
  expect(screen.getByText("请填写声音描述。")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("声音描述"), "成年女性，语气柔和");
  expect(screen.queryByText("请填写声音描述。")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "生成语音" }));
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      workflow: "tts",
      audio_model: "ming3",
      instruct: "成年女性，语气柔和",
      prompt: "今天辛苦了。",
      target_id: null,
    }),
  );
  expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("conversion_mode");
  expect(JSON.parse(localStorage.getItem("studio-audio-draft") ?? "null")).toMatchObject({
    text: "今天辛苦了。",
  });
  await userEvent.selectOptions(screen.getByLabelText("语音模型"), "breeze2");
  expect(screen.getByText("未安装权重")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "生成语音" })).toBeDisabled();
  expect(screen.queryByLabelText("声音描述")).not.toBeInTheDocument();
});
it("换声要求两段音频，源和参考ID分开，不展示未声明的风格转换", async () => {
  const { onSubmit } = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  expect(screen.queryByLabelText("转换方式")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "开始声音转换" })).toBeDisabled();
  await userEvent.upload(
    screen.getByLabelText("原录音", { selector: "input" }),
    new File(["wav"], "source.wav", { type: "audio/wav" }),
  );
  await userEvent.upload(
    screen.getByLabelText("目标参考音", { selector: "input" }),
    new File(["wav"], "reference.wav", { type: "audio/wav" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "开始声音转换" }));
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      workflow: "voice_convert",
      audio_model: "meanvc2",
      target_id: "source.wav",
      reference_id: "reference.wav",
    }),
  );
});
it("模型加载退出取消请求；上传途中退出会终止请求，不再写草稿", async () => {
  const { unmount, fetch } = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  let signal: AbortSignal | null | undefined;
  fetch.mockImplementation(async (_url, options) => {
    signal = options?.signal;
    return new Promise(() => {});
  });
  fireEvent.change(screen.getByLabelText("原录音", { selector: "input" }), {
    target: { files: [new File(["wav"], "source.wav")] },
  });
  await waitFor(() => expect(signal).toBeDefined());
  unmount();
  expect(signal?.aborted).toBe(true);
});
it("声音设计不需要参考；选择可选参考后自动填写文字，克隆不强制描述", async () => {
  const original = models[0].capabilities;
  models[0].capabilities = {
    ...original,
    reference_audio: true,
    reference_audio_optional: true,
    reference_text: true,
  };
  try {
    const { onSubmit } = setup();
    await screen.findByLabelText("声音描述");
    await userEvent.type(screen.getByLabelText("台词"), "你好。");
    await userEvent.upload(
      screen.getByLabelText("目标参考音（可选）", { selector: "input" }),
      new File(["wav"], "voice.wav", { type: "audio/wav" }),
    );
    await waitFor(() => expect(screen.getByLabelText(/参考音文字/)).toHaveValue("自动参考台词"));
    expect(screen.getByRole("button", { name: "生成语音" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "生成语音" }));
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({
        reference_id: "voice.wav",
        reference_text: "自动参考台词",
        instruct: "",
      }),
    );
  } finally {
    models[0].capabilities = original;
  }
});

function cloneDraft(reference = "first.wav", text = "") {
  models[0].capabilities = {
    voice_design: true,
    reference_audio: true,
    reference_audio_optional: true,
    reference_text: true,
  };
  localStorage.setItem(
    "studio-audio-draft",
    JSON.stringify({
      workflow: "tts",
      model: "ming3",
      text: "你好",
      referenceText: text,
      reference: { id: reference, name: reference, media_type: "audio/wav", deleted: false },
    }),
  );
}
it("转写失败可重试，已有校正草稿不重新识别", async () => {
  const original = models[0].capabilities;
  cloneDraft();
  try {
    const { fetch, unmount } = setup();
    const base = fetch.getMockImplementation();
    let attempts = 0;
    fetch.mockImplementation(async (url, options) => {
      if (String(url).endsWith("/transcript")) {
        attempts++;
        return attempts === 1
          ? Response.json({ detail: "识别暂时失败" }, { status: 503 })
          : Response.json({ text: "重试识别结果" });
      }
      if (!base) throw new Error("missing base mock");
      return base(url, options);
    });
    await screen.findByText(/识别暂时失败/);
    await userEvent.click(screen.getByRole("button", { name: "重试识别" }));
    await waitFor(() => expect(screen.getByLabelText(/参考音文字/)).toHaveValue("重试识别结果"));
    unmount();
    localStorage.clear();
    cloneDraft("saved.wav", "用户已校正");
    const restored = setup();
    await screen.findByLabelText(/参考音文字/);
    expect(screen.getByLabelText(/参考音文字/)).toHaveValue("用户已校正");
    expect(restored.fetch.mock.calls.some(([url]) => String(url).endsWith("/transcript"))).toBe(
      false,
    );
  } finally {
    models[0].capabilities = original;
  }
});
it("更换参考取消旧识别，过时结果不能覆盖新参考；换声不调用转写", async () => {
  const original = models[0].capabilities;
  cloneDraft();
  try {
    const { fetch } = setup();
    const base = fetch.getMockImplementation();
    let finishOld: ((value: Response) => void) | undefined;
    let oldSignal: AbortSignal | null | undefined;
    fetch.mockImplementation(async (url, options) => {
      if (url === "/api/files/first.wav/transcript") {
        oldSignal = options?.signal;
        return new Promise<Response>((resolve) => {
          finishOld = resolve;
        });
      }
      if (url === "/api/files/next.wav/transcript") return Response.json({ text: "新参考文字" });
      if (!base) throw new Error("missing base mock");
      return base(url, options);
    });
    await waitFor(() => expect(finishOld).toBeDefined());
    await userEvent.upload(
      screen.getByLabelText("目标参考音（可选）", { selector: "input" }),
      new File(["wav"], "next.wav", { type: "audio/wav" }),
    );
    await waitFor(() => expect(screen.getByLabelText(/参考音文字/)).toHaveValue("新参考文字"));
    expect(oldSignal?.aborted).toBe(true);
    await act(async () => {
      finishOld?.(Response.json({ text: "过时文字" }));
    });
    await waitFor(() => expect(screen.getByLabelText(/参考音文字/)).toHaveValue("新参考文字"));
    const count = fetch.mock.calls.filter(([url]) => String(url).endsWith("/transcript")).length;
    await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
    await userEvent.upload(
      screen.getByLabelText("目标参考音", { selector: "input" }),
      new File(["wav"], "convert.wav", { type: "audio/wav" }),
    );
    expect(fetch.mock.calls.filter(([url]) => String(url).endsWith("/transcript"))).toHaveLength(
      count,
    );
  } finally {
    models[0].capabilities = original;
  }
});
