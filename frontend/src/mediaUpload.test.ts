import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { uploadMedia } from "./mediaUpload";

class FakeXHR {
  static latest: FakeXHR;
  upload = {
    onprogress: null as ((event: ProgressEvent) => void) | null,
    onload: null as (() => void) | null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;
  timeout = 0;
  status = 200;
  responseText = '{"id":"file"}';
  open = vi.fn();
  setRequestHeader = vi.fn();
  send = vi.fn();
  abort = vi.fn(() => this.onabort?.());
  constructor() {
    FakeXHR.latest = this;
  }
}
beforeEach(() => {
  vi.stubGlobal("XMLHttpRequest", FakeXHR);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  sessionStorage.clear();
});
function start() {
  const controller = new AbortController();
  const progress = vi.fn();
  const form = new FormData();
  form.append("file", new File(["data"], "file.jpg"));
  const promise = uploadMedia("/files", form, "csrf", controller.signal, progress);
  return { promise, progress, controller, xhr: FakeXHR.latest, form };
}
it("传输超过原有全部时限仍可完成，保留字段与认证来源", async () => {
  vi.useFakeTimers();
  sessionStorage.setItem("minimax.origin", "development");
  const { xhr, promise, form } = start();
  expect(xhr.open).toHaveBeenCalledWith("POST", "/api/files");
  expect(xhr.send).toHaveBeenCalledWith(form);
  expect(xhr.setRequestHeader).toHaveBeenCalledWith("X-CSRF-Token", "csrf");
  expect(xhr.setRequestHeader).toHaveBeenCalledWith("X-MiniMax-Origin", "development");
  expect(xhr.timeout).toBe(0);
  await vi.advanceTimersByTimeAsync(31 * 60_000);
  expect(xhr.abort).not.toHaveBeenCalled();
  xhr.onload?.();
  await expect(promise).resolves.toEqual({ id: "file" });
});
it("进度不提前四舍五入到100%，传输结束后等待服务器确认", async () => {
  const { xhr, promise, progress } = start();
  expect(progress).toHaveBeenLastCalledWith({ phase: "upload", percent: null });
  xhr.upload.onprogress?.({ lengthComputable: true, loaded: 999, total: 1000 } as ProgressEvent);
  expect(progress).toHaveBeenLastCalledWith({ phase: "upload", percent: 99 });
  xhr.upload.onload?.();
  expect(progress).toHaveBeenLastCalledWith({ phase: "processing", percent: 100 });
  let settled = false;
  void promise.then(() => {
    settled = true;
  });
  await Promise.resolve();
  expect(settled).toBe(false);
  xhr.onload?.();
  await promise;
  expect(xhr.upload.onprogress).toBeNull();
  expect(xhr.upload.onload).toBeNull();
});
it("未知总量保持不确定进度，取消中断请求并清理回调", async () => {
  const { xhr, promise, controller, progress } = start();
  xhr.upload.onprogress?.({ lengthComputable: false, loaded: 1, total: 0 } as ProgressEvent);
  expect(progress).toHaveBeenLastCalledWith({ phase: "upload", percent: null });
  controller.abort();
  await expect(promise).rejects.toMatchObject({ name: "AbortError" });
  expect(xhr.abort).toHaveBeenCalledOnce();
  expect(xhr.onload).toBeNull();
  expect(xhr.upload.onload).toBeNull();
});
it.each([
  [413, '{"detail":"文件过大"}', "文件过大"],
  [200, "proxy html", "响应无效"],
  [200, "{}", "缺少文件信息"],
])("响应 %s %s 不误报成功", async (status, body, message) => {
  const { xhr, promise } = start();
  xhr.status = status as number;
  xhr.responseText = body as string;
  xhr.onload?.();
  await expect(promise).rejects.toThrow(message as string);
});
