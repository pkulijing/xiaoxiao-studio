import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AudioReferenceMaker } from "./AudioReferenceMaker";
import {
  extractLocalAudioClip,
  fastLocalClipAvailable,
  localClipUnavailable,
} from "./localAudioClip";
import { TestUploadXHR } from "./testUploadXHR";

vi.mock("./localAudioClip", () => ({
  extractLocalAudioClip: vi.fn(),
  localClipUnavailable: vi.fn(),
  fastLocalClipAvailable: vi.fn(),
}));
const asset = {
  id: "made-reference",
  name: "reference.wav",
  media_type: "audio/wav",
  duration: 12,
  deleted: false,
  width: 0,
  height: 0,
};
beforeEach(() => {
  vi.mocked(fastLocalClipAvailable).mockReset().mockReturnValue(false);
  vi.mocked(localClipUnavailable).mockReset().mockReturnValue("");
  vi.mocked(extractLocalAudioClip)
    .mockReset()
    .mockResolvedValue(
      new File([new Uint8Array(1024)], "short-reference.webm", { type: "audio/webm" }),
    );
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal("MediaRecorder", class {});
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview"), revokeObjectURL: vi.fn() }),
  );
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
it("快速提取失败可主动兼容重试，始终只上传短片段", async () => {
  vi.mocked(fastLocalClipAvailable).mockReturnValue(true);
  vi.mocked(extractLocalAudioClip).mockRejectedValueOnce(new Error("此音轨无法快速解码"));
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(asset));
  setup();
  fireEvent.change(screen.getByLabelText("选择音频或视频"), {
    target: { files: [new File(["source"], "long.mp4", { type: "video/mp4" })] },
  });
  expect(screen.getByText(/本地快速提取/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await screen.findByText("此音轨无法快速解码");
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /改用兼容提取/ }));
  await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  expect(extractLocalAudioClip).toHaveBeenLastCalledWith(
    expect.any(File),
    expect.objectContaining({ mode: "realtime" }),
  );
  expect(((fetch.mock.calls[0][1]?.body as FormData).get("file") as File).name).toBe(
    "short-reference.webm",
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
function setup() {
  const onSelect = vi.fn();
  const onClose = vi.fn();
  const result = render(<AudioReferenceMaker csrf="csrf" onSelect={onSelect} onClose={onClose} />);
  return { ...result, onSelect, onClose };
}
it.each([14, 250])("%s MiB长MP4只上传12秒短音频；卸载释放URL", async (megabytes) => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(asset));
  const { onSelect, unmount } = setup();
  const longFile = new File(["mp4"], "speech.mp4", { type: "video/mp4" });
  Object.defineProperty(longFile, "size", { value: megabytes * 1024 * 1024 });
  fireEvent.change(screen.getByLabelText("选择音频或视频"), { target: { files: [longFile] } });
  expect(await screen.findByLabelText("选中视频预览")).toHaveAttribute("src", "blob:preview");
  fireEvent.change(screen.getByLabelText("开始时间（秒）"), { target: { value: "180" } });
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "192" } });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(asset));
  const [url, options] = fetch.mock.calls[0];
  expect(url).toBe("/api/audio/reference");
  const body = options?.body as FormData;
  expect(body.get("start")).toBe("0");
  expect(body.get("end")).toBe("12");
  expect((body.get("file") as File).name).toBe("short-reference.webm");
  expect((body.get("file") as File).size).toBe(1024);
  expect(extractLocalAudioClip).toHaveBeenCalledWith(
    expect.any(File),
    expect.objectContaining({ start: 180, end: 192 }),
  );
  expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe("csrf");
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:preview");
});
it("无效选段有说明，新选择中止旧上传且旧结果不能覆盖", async () => {
  let finish: ((response: Response) => void) | undefined;
  let signal: AbortSignal | null | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, options) => {
    signal = options?.signal;
    return new Promise<Response>((resolve) => {
      finish = resolve;
    });
  });
  const { onSelect } = setup();
  const choose = (name: string) =>
    fireEvent.change(screen.getByLabelText("选择音频或视频"), {
      target: { files: [new File(["wav"], name, { type: "audio/wav" })] },
    });
  choose("first.wav");
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "3" } });
  expect(screen.getByText(/选段须为 5/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "12" } });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(finish).toBeDefined());
  choose("second.wav");
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    finish?.(Response.json(asset));
  });
  expect(onSelect).not.toHaveBeenCalled();
});
it("不安全连接解释HTTPS要求，不请求麦克风", () => {
  vi.stubGlobal("isSecureContext", false);
  setup();
  fireEvent.click(screen.getByRole("button", { name: "现场录音" }));
  expect(screen.getByText(/需要 HTTPS/)).toBeInTheDocument();
});
it("录音停止与卸载释放track、timer、预览URL，迟到授权也回收", async () => {
  let granted: ((stream: MediaStream) => void) | undefined;
  const stop = vi.fn();
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: {
      getUserMedia: vi.fn(
        () =>
          new Promise<MediaStream>((resolve) => {
            granted = resolve;
          }),
      ),
    },
  });
  const { unmount } = setup();
  fireEvent.click(screen.getByRole("button", { name: "现场录音" }));
  fireEvent.click(screen.getByRole("button", { name: "开始录音" }));
  unmount();
  await act(async () => {
    granted?.({ getTracks: () => [{ stop }] } as unknown as MediaStream);
  });
  expect(stop).toHaveBeenCalledOnce();
});
it("录音30秒自动停止并生成可预览文件，释放麦克风和定时器", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
  const stopTrack = vi.fn();
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop: stopTrack }] })) },
  });
  class Recorder {
    static isTypeSupported(type: string) {
      return type === "audio/mp4";
    }
    state = "inactive";
    mimeType = "audio/mp4";
    ondataavailable: ((event: BlobEvent) => void) | null = null;
    onstop: (() => void) | null = null;
    onerror: (() => void) | null = null;
    start() {
      this.state = "recording";
    }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({
        data: new Blob(["recorded audio"], { type: this.mimeType }),
      } as BlobEvent);
      this.onstop?.();
    }
  }
  vi.stubGlobal("MediaRecorder", Recorder);
  const { unmount } = setup();
  fireEvent.click(screen.getByRole("button", { name: "现场录音" }));
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "开始录音" }));
  });
  expect(screen.getByLabelText("已录秒数")).toHaveTextContent("0.0");
  act(() => vi.advanceTimersByTime(30_000));
  expect(screen.getByLabelText("选中音频预览")).toHaveAttribute("src", "blob:preview");
  expect(screen.getByLabelText("结束时间（秒）")).toHaveValue(30);
  expect(screen.getByText("现场参考录音.m4a")).toBeInTheDocument();
  expect(stopTrack).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "重录" }));
  });
  act(() => vi.advanceTimersByTime(2000));
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:preview");
  expect(stopTrack).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

it("HTTP缺少本地能力给出原因；只有主动选择才整段上传", async () => {
  vi.stubGlobal("isSecureContext", false);
  vi.mocked(localClipUnavailable).mockReturnValue("当前浏览器不支持本地音频提取，请更换浏览器。");
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(asset));
  setup();
  fireEvent.change(screen.getByLabelText("选择音频或视频"), {
    target: { files: [new File(["original"], "long.mp4", { type: "video/mp4" })] },
  });
  fireEvent.change(screen.getByLabelText("开始时间（秒）"), { target: { value: "180" } });
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "192" } });
  expect(screen.getByText(/当前浏览器不支持本地音频提取/)).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: /仍上传整段/ }));
  await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  const body = fetch.mock.calls[0][1]?.body as FormData;
  expect((body.get("file") as File).name).toBe("long.mp4");
  expect(body.get("start")).toBe("180");
  expect(body.get("end")).toBe("192");
});
it("本地提取取消与空输出都不会上传原始长文件", async () => {
  let finish: ((file: File) => void) | undefined;
  let signal: AbortSignal | undefined;
  vi.mocked(extractLocalAudioClip).mockImplementation(async (_file, options) => {
    signal = options.signal;
    return new Promise<File>((resolve) => {
      finish = resolve;
    });
  });
  const fetch = vi.spyOn(globalThis, "fetch");
  const { onSelect } = setup();
  const choose = (name: string) =>
    fireEvent.change(screen.getByLabelText("选择音频或视频"), {
      target: { files: [new File(["original"], name, { type: "video/mp4" })] },
    });
  choose("long.mp4");
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  expect(await screen.findByRole("button", { name: /本地提取/ })).toHaveTextContent("12.0");
  choose("new.mp4");
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    finish?.(new File(["short"], "short.webm"));
  });
  expect(fetch).not.toHaveBeenCalled();
  expect(onSelect).not.toHaveBeenCalled();
  vi.mocked(extractLocalAudioClip).mockResolvedValue(new File([], "empty.webm"));
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("结果为空");
  expect(fetch).not.toHaveBeenCalled();
});

it("短片段上传不设置3分钟截止，展示进度并可取消", async () => {
  const timer = vi.spyOn(window, "setTimeout");
  let finish: ((response: Response) => void) | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  const { onSelect } = setup();
  fireEvent.change(screen.getByLabelText("选择音频或视频"), {
    target: { files: [new File(["wav"], "source.wav")] },
  });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(finish).toBeDefined());
  expect(timer.mock.calls.some(([, delay]) => delay === 180_000)).toBe(false);
  act(() =>
    TestUploadXHR.latest.upload.onprogress?.({
      lengthComputable: true,
      loaded: 52,
      total: 100,
    } as ProgressEvent),
  );
  expect(screen.getByRole("progressbar", { name: "短片段上传进度" })).toHaveAttribute(
    "value",
    "52",
  );
  act(() => TestUploadXHR.latest.upload.onload?.());
  expect(screen.getByRole("status", { name: "短片段上传状态" })).toHaveTextContent("服务器处理中");
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "取消本次处理" }));
  await act(async () => finish?.(Response.json(asset)));
  expect(onSelect).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeEnabled();
});

it.each([60, 59.9, 60.1])(
  "源录音整段使用，浏览器时长 %s 秒不套用参考音选段校验",
  async (metadataSeconds) => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
    const stopTrack = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop: stopTrack }] })) },
    });
    class Recorder {
      static isTypeSupported() {
        return true;
      }
      state = "inactive";
      mimeType = "audio/webm";
      ondataavailable: ((event: BlobEvent) => void) | null = null;
      onstop: (() => void) | null = null;
      onerror: (() => void) | null = null;
      start() {
        this.state = "recording";
      }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({
          data: new Blob(["recorded"], { type: this.mimeType }),
        } as BlobEvent);
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", Recorder);
    const fetch = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(Response.json({ ...asset, duration: Math.min(60, metadataSeconds) }));
    const onSelect = vi.fn();
    render(
      <AudioReferenceMaker
        csrf="csrf"
        purpose="source"
        maxSeconds={60}
        onSelect={onSelect}
        onClose={vi.fn()}
      />,
    );
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "开始录音" })));
    act(() => vi.advanceTimersByTime(31_000));
    expect(screen.getByRole("button", { name: "停止录音" })).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(29_000));
    const preview = screen.getByLabelText("选中音频预览");
    Object.defineProperty(preview, "duration", { configurable: true, value: metadataSeconds });
    fireEvent.loadedMetadata(preview);
    expect(screen.queryByText("结束时间不能超过文件时长。")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "使用这段录音" })).toBeEnabled();
    expect(stopTrack).toHaveBeenCalledOnce();
    if (metadataSeconds === 60.1) {
      vi.mocked(HTMLMediaElement.prototype.pause).mockClear();
      Object.defineProperty(preview, "currentTime", { configurable: true, value: 60.05 });
      fireEvent.timeUpdate(preview);
      expect(HTMLMediaElement.prototype.pause).not.toHaveBeenCalled();
    }
    expect(screen.queryByLabelText("结束时间（秒）")).not.toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "使用这段录音" })));
    expect(fetch.mock.calls[0][0]).toBe("/api/audio/source");
    const body = fetch.mock.calls[0][1]?.body as FormData;
    expect((body.get("file") as File).name).toBe("现场录音.webm");
    expect(body.has("end")).toBe(false);
    expect(body.get("recording_limit")).toBe("60");
    expect(extractLocalAudioClip).not.toHaveBeenCalled();
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ duration: Math.min(60, metadataSeconds) }),
    );
  },
);
