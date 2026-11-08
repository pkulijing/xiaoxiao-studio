import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AudioReferenceMaker } from "./AudioReferenceMaker";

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
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal("MediaRecorder", class {});
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview"), revokeObjectURL: vi.fn() }),
  );
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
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
it("MP4本地预览与明确秒数裁切，上传返回参考资产；卸载释放URL", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(asset));
  const { onSelect, unmount } = setup();
  fireEvent.change(screen.getByLabelText("选择音频或视频"), {
    target: { files: [new File(["mp4"], "speech.mp4", { type: "video/mp4" })] },
  });
  expect(await screen.findByLabelText("选中视频预览")).toHaveAttribute("src", "blob:preview");
  fireEvent.change(screen.getByLabelText("开始时间（秒）"), { target: { value: "11" } });
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "23" } });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(asset));
  const [url, options] = fetch.mock.calls[0];
  expect(url).toBe("/api/audio/reference");
  const body = options?.body as FormData;
  expect(body.get("start")).toBe("11");
  expect(body.get("end")).toBe("23");
  expect((body.get("file") as File).name).toBe("speech.mp4");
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
