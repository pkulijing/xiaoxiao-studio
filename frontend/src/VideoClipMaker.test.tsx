import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { extractLocalVideoClip, localVideoClipUnavailable } from "./localVideoClip";
import { uploadMedia } from "./mediaUpload";
import { VideoClipMaker } from "./VideoClipMaker";

vi.mock("./localVideoClip", () => ({
  extractLocalVideoClip: vi.fn(),
  localVideoClipUnavailable: vi.fn(),
}));
vi.mock("./mediaUpload", () => ({
  uploadMedia: vi.fn(),
  initialUploadProgress: { phase: "upload", percent: null },
}));
const asset = {
  id: "clip",
  name: "clip.mp4",
  width: 100,
  height: 200,
  deleted: false,
  media_type: "video/mp4" as const,
  duration: 400,
};
const clip = new File(["clip"], "trim.mp4", { type: "video/mp4" });
beforeEach(() => {
  vi.mocked(localVideoClipUnavailable).mockReturnValue("");
  vi.mocked(extractLocalVideoClip).mockReset().mockResolvedValue(clip);
  vi.mocked(uploadMedia).mockReset().mockResolvedValue(asset);
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:video"), revokeObjectURL: vi.fn() }),
  );
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function setup(file = new File(["long"], "long.mp4", { type: "video/mp4" })) {
  const onSelect = vi.fn();
  const onClose = vi.fn();
  const result = render(
    <VideoClipMaker csrf="csrf" initialFile={file} onSelect={onSelect} onClose={onClose} />,
  );
  return { ...result, onSelect, onClose, file };
}
function metadata(duration = 600) {
  const video = screen.getByLabelText("视频选段预览");
  Object.defineProperty(video, "duration", { value: duration, configurable: true });
  fireEvent.loadedMetadata(video);
  return video;
}
it("元数据未知不能提交；默认全选，超过五分钟的选段只上传裁剪结果", async () => {
  const file = new File(["source"], "long.mp4", { type: "video/mp4" });
  Object.defineProperty(file, "size", { value: 300 * 1024 * 1024 });
  const { onSelect } = setup(file);
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeDisabled();
  metadata();
  expect(screen.getByLabelText("结束时间（秒）")).toHaveValue(600);
  fireEvent.change(screen.getByLabelText("开始时间（秒）"), { target: { value: "100" } });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(asset));
  expect(extractLocalVideoClip).toHaveBeenCalledWith(
    file,
    expect.objectContaining({ start: 100, end: 600 }),
  );
  expect(uploadMedia).toHaveBeenCalledWith(
    "/video-head-swaps/source",
    expect.any(FormData),
    "csrf",
    expect.any(AbortSignal),
    expect.any(Function),
  );
  expect(vi.mocked(uploadMedia).mock.calls[0][1].get("file")).toBe(clip);
});
it.each([
  [0, 0],
  [-1, 5],
  [1, 1.01],
  [0, 601],
])("拒绝非法范围 %s 到 %s", (start, end) => {
  setup();
  metadata();
  fireEvent.change(screen.getByLabelText("开始时间（秒）"), { target: { value: String(start) } });
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: String(end) } });
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeDisabled();
});
it("滑杆与数字同步，播放位置可以设为起止点", () => {
  setup();
  const video = metadata() as HTMLVideoElement;
  fireEvent.change(screen.getByLabelText("开始滑杆"), { target: { value: "20" } });
  expect(screen.getByLabelText("开始时间（秒）")).toHaveValue(20);
  video.currentTime = 30;
  fireEvent.click(screen.getByRole("button", { name: "当前位置设为终点" }));
  expect(screen.getByLabelText("结束时间（秒）")).toHaveValue(30);
});
it("本地失败仅在主动选择后上传整段到服务器裁剪", async () => {
  vi.mocked(extractLocalVideoClip).mockRejectedValue(new Error("不支持音轨"));
  setup();
  metadata();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await screen.findByText("不支持音轨");
  expect(uploadMedia).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /上传原视频并由服务器截取/ }));
  await waitFor(() => expect(uploadMedia).toHaveBeenCalledOnce());
  expect(vi.mocked(uploadMedia).mock.calls[0][0]).toBe("/video/clip");
  expect(vi.mocked(uploadMedia).mock.calls[0][1].get("end")).toBe("600");
});
it("取消与卸载阻止迟到结果上传并释放预览URL", async () => {
  let resolve: (file: File) => void = () => {};
  vi.mocked(extractLocalVideoClip).mockImplementation(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  const { unmount } = setup();
  metadata();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  const signal = vi.mocked(extractLocalVideoClip).mock.calls[0][1].signal;
  fireEvent.click(screen.getByRole("button", { name: "取消本次处理" }));
  expect(signal?.aborted).toBe(true);
  resolve(clip);
  await Promise.resolve();
  expect(uploadMedia).not.toHaveBeenCalled();
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:video");
});
it("已有资产直接发送ID和自由选段，不下载或本地转换", async () => {
  const onSelect = vi.fn();
  render(<VideoClipMaker csrf="csrf" source={asset} onSelect={onSelect} onClose={() => {}} />);
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "330" } });
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(asset));
  expect(extractLocalVideoClip).not.toHaveBeenCalled();
  const body = vi.mocked(uploadMedia).mock.calls[0][1];
  expect(body.get("source_id")).toBe("clip");
  expect(body.get("end")).toBe("330");
  expect(body.get("file")).toBeNull();
});

it("选段最小一帧，既可小于两秒，也可超过五分钟", () => {
  setup();
  metadata();
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: String(1 / 24) } });
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeEnabled();
  fireEvent.change(screen.getByLabelText("结束时间（秒）"), { target: { value: "599" } });
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeEnabled();
});
it("不支持本地裁剪时，大文件不能意外整段上传", () => {
  vi.mocked(localVideoClipUnavailable).mockReturnValue("浏览器不支持");
  const file = new File(["large"], "large.mp4");
  Object.defineProperty(file, "size", { value: 300 * 1024 * 1024 });
  setup(file);
  metadata();
  expect(screen.getByRole("button", { name: "截取并使用" })).toBeDisabled();
  expect(screen.getByRole("button", { name: /上传原视频并由服务器截取/ })).toBeDisabled();
  expect(uploadMedia).not.toHaveBeenCalled();
});
it("处理过程中换文件或卸载会取消，迟到结果不能上传", async () => {
  let resolve: (file: File) => void = () => {};
  vi.mocked(extractLocalVideoClip).mockImplementation(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  const { unmount } = setup();
  metadata();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  const signal = vi.mocked(extractLocalVideoClip).mock.calls[0][1].signal;
  fireEvent.change(screen.getByLabelText("选择本地 MP4 视频"), {
    target: { files: [new File(["next"], "next.mp4")] },
  });
  expect(signal?.aborted).toBe(true);
  resolve(clip);
  await Promise.resolve();
  expect(uploadMedia).not.toHaveBeenCalled();
  metadata();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  const secondSignal = vi.mocked(extractLocalVideoClip).mock.calls[1][1].signal;
  unmount();
  expect(secondSignal?.aborted).toBe(true);
  resolve(clip);
  await Promise.resolve();
  expect(uploadMedia).not.toHaveBeenCalled();
});
it("上传中关闭会取消，迟到响应不能选择素材", async () => {
  let resolve: (value: typeof asset) => void = () => {};
  vi.mocked(uploadMedia).mockImplementation(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  const { onSelect, onClose } = setup();
  metadata();
  fireEvent.click(screen.getByRole("button", { name: "截取并使用" }));
  await waitFor(() => expect(uploadMedia).toHaveBeenCalledOnce());
  const signal = vi.mocked(uploadMedia).mock.calls[0][3];
  fireEvent.click(screen.getByRole("button", { name: "关闭" }));
  expect(signal.aborted).toBe(true);
  expect(onClose).toHaveBeenCalledOnce();
  resolve(asset);
  await Promise.resolve();
  expect(onSelect).not.toHaveBeenCalled();
});
it("弹窗初始聚焦、Tab循环、Escape关闭并在卸载后恢复焦点和滚动", () => {
  const trigger = document.createElement("button");
  document.body.append(trigger);
  trigger.focus();
  const originalOverflow = document.body.style.overflow;
  const { onClose, unmount } = setup();
  const close = screen.getByRole("button", { name: "关闭" });
  expect(close).toHaveFocus();
  metadata();
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(screen.getByRole("button", { name: "截取并使用" })).toHaveFocus();
  fireEvent.keyDown(document, { key: "Tab" });
  expect(close).toHaveFocus();
  const file = screen.getByLabelText("选择本地 MP4 视频");
  expect(document.activeElement).not.toBe(trigger);
  file.focus();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(onClose).toHaveBeenCalledOnce();
  unmount();
  expect(trigger).toHaveFocus();
  expect(document.body.style.overflow).toBe(originalOverflow);
  trigger.remove();
});
