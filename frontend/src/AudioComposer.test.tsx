import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AudioComposer } from "./AudioComposer";
import type { AudioModel } from "./api";
import { uploadAudioSource } from "./audioSourceUpload";
import type { JobPayload } from "./storage";
import { TestUploadXHR } from "./testUploadXHR";

vi.mock("./audioSourceUpload");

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
    id: "morpheus",
    label: "mOrpheus · 3B",
    workflow: "tts",
    available: true,
    capabilities: { languages: ["English"], voices: ["baddy"], max_text: 1000 },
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
  vi.mocked(uploadAudioSource).mockReset();
  vi.mocked(uploadAudioSource).mockImplementation(async (file, _csrf, signal, progress) => {
    progress({ phase: "upload", percent: 50 });
    const body = new FormData();
    body.append("file", file);
    const response = await fetch("/api/audio/source", { method: "POST", body, signal });
    return response.json();
  });
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function setup(availableModels = models) {
  const onSubmit = vi.fn(async (_payload: Omit<JobPayload, "id">) => {});
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (url === "/api/audio/models") return Response.json({ models: availableModels });
    if (String(url).endsWith("/transcript")) return Response.json({ text: "自动参考台词" });
    if (url === "/api/files" || url === "/api/audio/source") {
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

it("长录音上传显示进度和取消，取消后可以重新上传", async () => {
  setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  vi.mocked(uploadAudioSource).mockImplementation((_file, _csrf, signal, progress) => {
    progress({ phase: "upload", percent: 37 });
    return new Promise((_resolve, reject) =>
      signal.addEventListener("abort", () => reject(new DOMException("取消", "AbortError"))),
    );
  });
  fireEvent.change(screen.getByLabelText("原录音", { selector: "input" }), {
    target: { files: [new File(["wav"], "long.wav")] },
  });
  await screen.findByText(/正在上传原录音：37%/);
  await userEvent.click(screen.getByRole("button", { name: "取消上传" }));
  await screen.findByText("上传已取消，可以重新选择文件上传。");
  expect(screen.getByLabelText("原录音", { selector: "input" })).toBeEnabled();
});
it("长源资产不能用作参考，恢复草稿时就阻止提交和转写", async () => {
  const original = models[0].capabilities;
  cloneDraft();
  const draft = JSON.parse(localStorage.getItem("studio-audio-draft") ?? "{}");
  draft.reference.duration = 300;
  localStorage.setItem("studio-audio-draft", JSON.stringify(draft));
  try {
    const { fetch } = setup();
    await screen.findByText(/目标参考音最长 90 秒/);
    expect(screen.getByRole("button", { name: "生成语音" })).toBeDisabled();
    expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/transcript"))).toBe(false);
  } finally {
    models[0].capabilities = original;
  }
});
it("源录音 600 秒可提交，超过 600 秒的旧草稿明确拒绝", async () => {
  localStorage.setItem(
    "studio-audio-draft",
    JSON.stringify({
      workflow: "voice_convert",
      model: "meanvc2",
      source: {
        id: "long",
        name: "long.wav",
        media_type: "audio/wav",
        deleted: false,
        duration: 600,
      },
      reference: {
        id: "ref",
        name: "ref.wav",
        media_type: "audio/wav",
        deleted: false,
        duration: 12,
      },
    }),
  );
  const first = setup();
  await screen.findByLabelText("语音模型");
  expect(screen.getByRole("button", { name: "开始声音转换" })).toBeEnabled();
  first.unmount();
  const draft = JSON.parse(localStorage.getItem("studio-audio-draft") ?? "{}");
  draft.source.duration = 600.1;
  localStorage.setItem("studio-audio-draft", JSON.stringify(draft));
  setup();
  await screen.findByText(/原录音最长 10 分钟/);
  expect(screen.getByRole("button", { name: "开始声音转换" })).toBeDisabled();
});
it("源文件超过 200 MiB 在上传前拒绝", async () => {
  setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  const file = new File(["wav"], "big.wav");
  Object.defineProperty(file, "size", { value: 200 * 1024 * 1024 + 1 });
  fireEvent.change(screen.getByLabelText("原录音", { selector: "input" }), {
    target: { files: [file] },
  });
  await screen.findByText("原录音不能超过 200 MiB。");
  expect(uploadAudioSource).not.toHaveBeenCalled();
});
it("上传取消后的迟到成功不写入草稿，卸载会取消源上传", async () => {
  const result = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  let finish: ((value: import("./api").ImageFile) => void) | undefined;
  let signal: AbortSignal | undefined;
  vi.mocked(uploadAudioSource).mockImplementation((_file, _csrf, abort) => {
    signal = abort;
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  fireEvent.change(screen.getByLabelText("原录音", { selector: "input" }), {
    target: { files: [new File(["wav"], "late.wav")] },
  });
  await screen.findByRole("button", { name: "取消上传" });
  await userEvent.click(screen.getByRole("button", { name: "取消上传" }));
  expect(signal?.aborted).toBe(true);
  await act(async () =>
    finish?.({
      id: "late",
      name: "late.wav",
      width: 0,
      height: 0,
      deleted: false,
      media_type: "audio/wav",
    }),
  );
  expect(JSON.parse(localStorage.getItem("studio-audio-draft") ?? "{}").source).toBeNull();
  fireEvent.change(screen.getByLabelText("原录音", { selector: "input" }), {
    target: { files: [new File(["wav"], "next.wav")] },
  });
  result.unmount();
  expect(signal?.aborted).toBe(true);
});
it("参考音大小仍限制 20 MiB，不走长源入口", async () => {
  const { fetch } = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  const file = new File(["wav"], "big.wav");
  Object.defineProperty(file, "size", { value: 20 * 1024 * 1024 + 1 });
  fireEvent.change(screen.getByLabelText("目标参考音", { selector: "input" }), {
    target: { files: [file] },
  });
  await screen.findByText("目标参考音不能超过 20 MiB。");
  expect(uploadAudioSource).not.toHaveBeenCalled();
  expect(fetch.mock.calls.some(([url]) => url === "/api/files")).toBe(false);
});

it("目标参考音使用统一上传进度，等待服务器响应期间允许取消", async () => {
  const { fetch } = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.click(screen.getByRole("button", { name: "声音转换" }));
  const fallback = fetch.getMockImplementation();
  const timer = vi.spyOn(window, "setTimeout");
  fetch.mockImplementation(async (url, options) => {
    if (url === "/api/files" && options?.method === "POST") return new Promise<Response>(() => {});
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  fireEvent.change(screen.getByLabelText("目标参考音", { selector: "input" }), {
    target: { files: [new File(["wav"], "target.wav")] },
  });
  act(() =>
    TestUploadXHR.latest.upload.onprogress?.({
      lengthComputable: true,
      loaded: 72,
      total: 100,
    } as ProgressEvent),
  );
  expect(screen.getByRole("progressbar", { name: "目标参考音上传进度" })).toHaveAttribute(
    "value",
    "72",
  );
  expect(timer.mock.calls.some(([, delay]) => delay === 60_000)).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "取消上传" }));
  expect(screen.getByLabelText("目标参考音", { selector: "input" })).toBeEnabled();
});

it("Breeze 长语音显示标点分段和六十分钟上限", async () => {
  setup();
  await screen.findByLabelText("语音模型");
  fireEvent.change(screen.getByLabelText("语音模型"), { target: { value: "breeze2" } });
  expect(screen.getByText(/总音频最长 60 分钟/)).toBeInTheDocument();
  expect(screen.getByText(/优先按句号、其次按逗号.*约 30 秒一段/)).toBeInTheDocument();
  expect(screen.getByLabelText("台词")).toHaveAttribute("maxlength", "8000");
});

it("mOrpheus 复用 TTS 表单并提交固定音色，切换长草稿时阻止超限提交", async () => {
  const { onSubmit } = setup();
  await screen.findByLabelText("声音描述");
  await userEvent.selectOptions(screen.getByLabelText("语音模型"), "morpheus");
  expect(screen.queryByLabelText("声音描述")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("目标参考音")).not.toBeInTheDocument();
  expect(screen.getByLabelText("预设音色")).toHaveValue("baddy");
  expect(screen.getByLabelText("语言")).toHaveValue("English");
  expect(screen.getByLabelText("台词")).toHaveAttribute("maxlength", "1000");
  await userEvent.type(screen.getByLabelText("台词"), "Hello <chuckle> friend.");
  await userEvent.click(screen.getByRole("button", { name: "生成语音" }));
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      workflow: "tts",
      audio_model: "morpheus",
      voice: "baddy",
      language: "English",
      prompt: "Hello <chuckle> friend.",
      instruct: "",
      reference_id: null,
    }),
  );
  await userEvent.selectOptions(screen.getByLabelText("语音模型"), "ming3");
  fireEvent.change(screen.getByLabelText("台词"), { target: { value: "a".repeat(1001) } });
  await userEvent.selectOptions(screen.getByLabelText("语音模型"), "morpheus");
  expect(screen.getByRole("button", { name: "生成语音" })).toBeDisabled();
  expect(screen.getByText("当前模型台词最多 1000 字符，请缩短台词。")).toBeInTheDocument();
});

it("只有 mOrpheus 就绪时，从声音转换返回 TTS 会初始化语言和音色", async () => {
  localStorage.setItem(
    "studio-audio-draft",
    JSON.stringify({
      workflow: "voice_convert",
      model: "meanvc2",
      language: "Chinese",
      voice: "",
      text: "Hello.",
    }),
  );
  setup(
    models.map((model) => ({ ...model, available: ["morpheus", "meanvc2"].includes(model.id) })),
  );
  await screen.findByLabelText("语音模型");
  await userEvent.click(screen.getByRole("button", { name: "文字生成语音" }));
  expect(screen.getByLabelText("语音模型")).toHaveValue("morpheus");
  expect(screen.getByLabelText("语言")).toHaveValue("English");
  expect(screen.getByLabelText("预设音色")).toHaveValue("baddy");
  expect(screen.getByRole("button", { name: "生成语音" })).toBeEnabled();
});

it("VoxCPM2 隐藏语言下拉并允许参考音免文字稿直接提交可控克隆", async () => {
  const voxcpmModel = {
    id: "voxcpm2",
    label: "VoxCPM2 · 2B",
    workflow: "tts" as const,
    available: true,
    capabilities: {
      voice_design: true,
      reference_audio: true,
      reference_audio_optional: true,
      reference_text: true,
      reference_text_optional: true,
      instruct: true,
    },
  };
  localStorage.setItem(
    "studio-audio-draft",
    JSON.stringify({
      workflow: "tts",
      model: "voxcpm2",
      text: "哎呀今天总算忙完了！",
      instruct: "语气轻快兴奋",
      referenceText: "",
      reference: {
        id: "ref-audio-1",
        name: "ref.wav",
        width: 0,
        height: 0,
        deleted: false,
        media_type: "audio/wav",
        duration: 4.2,
      },
    }),
  );
  let resolveTranscript: ((value: Response) => void) | undefined;
  const { onSubmit, fetch } = setup([...models, voxcpmModel]);
  fetch.mockImplementation((url) => {
    if (String(url).endsWith("/transcript")) {
      return new Promise<Response>((resolve) => {
        resolveTranscript = resolve;
      });
    }
    return Promise.resolve(Response.json({ models: [...models, voxcpmModel] }));
  });
  await screen.findByLabelText("参考音文字（可选，自动识别）");
  expect(screen.queryByLabelText("语言")).not.toBeInTheDocument();
  expect(screen.getByText(/原生 48 kHz 输出.*9 种中文方言/)).toBeInTheDocument();
  // Even while transcript is still loading in background, submit stays enabled for VoxCPM2.
  const submitButton = screen.getByRole("button", { name: "生成语音" });
  expect(submitButton).toBeEnabled();
  await userEvent.click(submitButton);
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      workflow: "tts",
      audio_model: "voxcpm2",
      prompt: "哎呀今天总算忙完了！",
      instruct: "语气轻快兴奋",
      reference_id: "ref-audio-1",
      reference_text: "",
    }),
  );
  resolveTranscript?.(Response.json({ text: "参考文本" }));
});
