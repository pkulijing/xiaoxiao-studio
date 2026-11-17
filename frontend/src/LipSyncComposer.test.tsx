import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import type { ImageFile } from "./api";
import { LipSyncComposer } from "./LipSyncComposer";
import { TestUploadXHR } from "./testUploadXHR";

const image: ImageFile = {
  id: "portrait",
  name: "portrait.png",
  width: 512,
  height: 512,
  deleted: false,
  media_type: "image/png",
};
const audio: ImageFile = {
  ...image,
  id: "speech",
  name: "speech.wav",
  media_type: "audio/wav",
  duration: 4,
};
const models = [
  {
    id: "soulx",
    label: "SoulX-FlashHead Pro",
    available: true,
    capabilities: { max_seconds: 60, prompt: false, seed: false },
  },
  {
    id: "h3",
    label: "MiniMax H3",
    available: true,
    capabilities: { max_seconds: 20, prompt: true, seed: true },
  },
];
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/lip-sync/models") return Response.json({ models });
    throw new Error(String(url));
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function setup(source: ImageFile | null = audio) {
  const onSubmit = vi.fn().mockResolvedValue(undefined);
  const onImageChange = vi.fn();
  const onAudioChange = vi.fn();
  const view = render(
    <LipSyncComposer
      csrf="csrf"
      disabled={false}
      image={image}
      audio={source}
      onImageChange={onImageChange}
      onAudioChange={onAudioChange}
      onChanged={vi.fn()}
      revision={0}
      onSubmit={onSubmit}
    />,
  );
  return { ...view, onSubmit, onImageChange, onAudioChange };
}
it("图片和语音即可提交，不要求提示词或固定时长", async () => {
  const { onSubmit } = setup();
  await userEvent.click(screen.getByRole("button", { name: "生成对口型视频" }));
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      workflow: "lip_sync",
      target_id: "portrait",
      reference_id: "speech",
      prompt: "",
      fast: false,
      aspect: "source",
      lip_sync_model: "soulx",
    }),
  );
  expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("seconds");
});
it("缺失、已删除和超过 60 秒的语音禁止生成", () => {
  const { rerender, onSubmit } = setup(null);
  expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeDisabled();
  rerender(
    <LipSyncComposer
      csrf="csrf"
      disabled={false}
      image={image}
      audio={{ ...audio, duration: 60.01 }}
      onImageChange={vi.fn()}
      onAudioChange={vi.fn()}
      onChanged={vi.fn()}
      revision={0}
      onSubmit={onSubmit}
    />,
  );
  expect(screen.getByText("语音最长 60 秒，请截取后重新选择。")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeDisabled();
});
it("释放模型沿用 CSRF，并显示服务器错误", async () => {
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      url === "/api/lip-sync/models"
        ? Response.json({ models })
        : Response.json({ detail: "正在生成，请稍后释放" }, { status: 409 }),
    );
  setup();
  await userEvent.click(screen.getByRole("button", { name: "释放模型" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("正在生成，请稍后释放");
  const options = fetch.mock.calls.find(([url]) => url === "/api/lip-sync/release")?.[1];
  expect(options?.method).toBe("POST");
  expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe("csrf");
});
it("非法格式和过大上传不发送请求", async () => {
  const fetch = vi.spyOn(globalThis, "fetch");
  setup(null);
  const file = new File(["x"], "big.wav", { type: "audio/wav" });
  Object.defineProperty(file, "size", { value: 200 * 1024 * 1024 + 1 });
  fireEvent.change(screen.getByLabelText("源语音"), { target: { files: [file] } });
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("200 MiB"));
  expect(fetch.mock.calls.every(([url]) => url === "/api/lip-sync/models")).toBe(true);
});

it("上传图片期间卸载会取消请求且不回填旧结果", async () => {
  let signal: AbortSignal | null | undefined;
  let complete: ((response: Response) => void) | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation((_url, opts) => {
    if (_url === "/api/lip-sync/models") return Promise.resolve(Response.json({ models }));
    signal = opts?.signal;
    return new Promise((resolve) => {
      complete = resolve;
    });
  });
  const { unmount, onImageChange } = setup(null);
  fireEvent.change(screen.getByLabelText("人物图片"), {
    target: { files: [new File(["image"], "face.png", { type: "image/png" })] },
  });
  expect(signal?.aborted).toBe(false);
  unmount();
  expect(signal?.aborted).toBe(true);
  complete?.(Response.json(image));
  await waitFor(() => expect(onImageChange).not.toHaveBeenCalled());
});

it.each(["image/jpeg", "image/png", "image/webp"])(
  "安卓相册无后缀 %s 图片沿用主站兼容上传",
  async (type) => {
    const fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url) =>
        Response.json(url === "/api/lip-sync/models" ? { models } : image),
      );
    const { onImageChange } = setup(null);
    const file = new File(["photo"], "1000070541", { type });
    Object.defineProperty(file, "size", {
      get: () => {
        throw new Error("相册文件不能预读 size");
      },
    });
    fireEvent.change(screen.getByLabelText("人物图片"), { target: { files: [file] } });
    await waitFor(() => expect(onImageChange).toHaveBeenCalledWith(image));
    const form = fetch.mock.calls.find(([url]) => url === "/api/files")?.[1]?.body as FormData;
    expect(form.get("file")).toBeInstanceOf(File);
    expect((form.get("file") as File).name).toMatch(/^upload\.(jpg|png|webp)$/);
  },
);

it("主站恢复对口型草稿、提交并显示可播放下载的视频", async () => {
  localStorage.setItem("studio-draft", JSON.stringify({ workflow: "lip_sync" }));
  localStorage.setItem("lip-sync-draft", JSON.stringify({ model: "h3" }));
  localStorage.setItem(
    "studio-selection",
    JSON.stringify({ target: image, lipAudio: audio, reference: null }),
  );
  const jobs: unknown[] = [];
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    if (url === "/api/lip-sync/models") return Response.json({ models });
    if (url === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (url === "/api/health") return Response.json({ comfy_available: true });
    if (url === "/api/jobs" && options?.method === "POST") {
      const job = {
        ...JSON.parse(String(options.body)),
        status: "completed",
        created_at: "2026-11-12",
        error: null,
        inputs: [image, audio],
        outputs: [
          { ...image, id: "video", name: "result.mp4", media_type: "video/mp4", duration: 4 },
        ],
      };
      jobs.push(job);
      return Response.json(job);
    }
    if (String(url).startsWith("/api/jobs"))
      return Response.json({ jobs, total: jobs.length, page: 1, page_size: 12, snapshot: 1 });
    throw new Error(String(url));
  });
  render(<App />);
  expect(await screen.findByRole("button", { name: "语音驱动人像" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.queryByLabelText("动作、镜头与声音描述")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "生成对口型视频" }));
  expect(await screen.findByRole("link", { name: "下载视频 ↓" })).toHaveAttribute(
    "href",
    "/api/files/video?download=true",
  );
  expect(screen.getByLabelText("生成视频")).toHaveAttribute("src", "/api/files/video");
  expect(screen.getByText("语音驱动人像 · MiniMax H3")).toBeInTheDocument();
  const submission = fetch.mock.calls.find(
    ([url, opts]) => url === "/api/jobs" && opts?.method === "POST",
  );
  expect(JSON.parse(String(submission?.[1]?.body))).toMatchObject({
    workflow: "lip_sync",
    lip_sync_model: "h3",
    target_id: "portrait",
    reference_id: "speech",
    prompt: "",
  });
  expect(new Headers(submission?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
});

it("切换 H3 保留素材，提交模型、动作描述及种子，并保存草稿", async () => {
  const { onSubmit, onImageChange, onAudioChange } = setup();
  await userEvent.selectOptions(await screen.findByLabelText("视频模型"), "h3");
  await userEvent.type(screen.getByLabelText("表演描述（可选）"), "自然抬手解释");
  await userEvent.type(screen.getByLabelText("种子（留空随机）"), "43");
  await userEvent.click(screen.getByRole("button", { name: "生成对口型视频" }));
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({
      lip_sync_model: "h3",
      prompt: "自然抬手解释",
      seed: 43,
      target_id: image.id,
      reference_id: audio.id,
    }),
  );
  expect(onImageChange).not.toHaveBeenCalled();
  expect(onAudioChange).not.toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem("lip-sync-draft") ?? "{}").model).toBe("h3");
});

it("从 SoulX 切换 H3 后按 20 秒限制拦截，切回不丢失素材", async () => {
  setup({ ...audio, duration: 20.01 });
  await waitFor(() => expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeEnabled());
  await userEvent.selectOptions(screen.getByLabelText("视频模型"), "h3");
  expect(screen.getByRole("alert")).toHaveTextContent("20 秒");
  expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeDisabled();
  await userEvent.selectOptions(screen.getByLabelText("视频模型"), "soulx");
  expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeEnabled();
});

it.each([15.6, 20])("H3 可提交 %s 秒语音并保留原素材", async (duration) => {
  localStorage.setItem("lip-sync-draft", JSON.stringify({ model: "h3" }));
  const { onSubmit } = setup({ ...audio, duration });
  const button = screen.getByRole("button", { name: "生成对口型视频" });
  await waitFor(() => expect(button).toBeEnabled());
  await userEvent.click(button);
  expect(onSubmit).toHaveBeenCalledWith(
    expect.objectContaining({ lip_sync_model: "h3", reference_id: audio.id }),
  );
});

it("保存的 H3 不可用时不静默切换到 SoulX", async () => {
  localStorage.setItem("lip-sync-draft", JSON.stringify({ model: "h3" }));
  vi.mocked(fetch).mockResolvedValue(
    Response.json({
      models: [models[0], { ...models[1], available: false, reason: "H3 节点未注册" }],
    }),
  );
  setup();
  expect(await screen.findByText("H3 节点未注册")).toBeInTheDocument();
  expect(screen.getByLabelText("视频模型")).toHaveValue("h3");
  expect(screen.getByRole("button", { name: "生成对口型视频" })).toBeDisabled();
});

it.each(["人物图片", "源语音"])("%s 上传显示进度，卸载中断请求且迟到结果不回填", async (label) => {
  const fallback = vi.mocked(fetch).getMockImplementation();
  let signal: AbortSignal | null | undefined;
  let finish: ((response: Response) => void) | undefined;
  vi.mocked(fetch).mockImplementation(async (url, options) => {
    if (options?.method === "POST") {
      signal = options.signal;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    }
    if (fallback) return fallback(url, options);
    throw new Error("缺少 mock");
  });
  const { unmount, onImageChange, onAudioChange } = setup();
  const file =
    label === "人物图片"
      ? new File(["png"], "p.png", { type: "image/png" })
      : new File(["wav"], "s.wav", { type: "audio/wav" });
  fireEvent.change(screen.getByLabelText(label, { selector: "input" }), {
    target: { files: [file] },
  });
  await waitFor(() => expect(finish).toBeDefined());
  act(() =>
    TestUploadXHR.latest.upload.onprogress?.({
      lengthComputable: true,
      loaded: 43,
      total: 100,
    } as ProgressEvent),
  );
  expect(screen.getByRole("progressbar", { name: `${label}上传进度` })).toHaveAttribute(
    "value",
    "43",
  );
  unmount();
  expect(signal?.aborted).toBe(true);
  finish?.(Response.json(label === "人物图片" ? image : audio));
  await Promise.resolve();
  expect(onImageChange).not.toHaveBeenCalled();
  expect(onAudioChange).not.toHaveBeenCalled();
});
