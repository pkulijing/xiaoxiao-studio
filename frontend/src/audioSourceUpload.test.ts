import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { uploadAudioSource } from "./audioSourceUpload";

class FakeXHR {
  static latest: FakeXHR;
  upload = { onprogress: null as ((event: ProgressEvent) => void) | null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;
  timeout = 0;
  status = 200;
  responseText = JSON.stringify({ id: "long", duration: 600 });
  open = vi.fn();
  setRequestHeader = vi.fn();
  send = vi.fn<(body: FormData) => void>();
  abort = vi.fn(() => this.onabort?.());
  constructor() {
    FakeXHR.latest = this;
  }
}
beforeEach(() => vi.stubGlobal("XMLHttpRequest", FakeXHR));
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});
it("开发验收的大音频上传保留开发来源", async () => {
  sessionStorage.setItem("minimax.origin", "development");
  const promise = uploadAudioSource(
    new File([], "sample.wav"),
    "csrf",
    new AbortController().signal,
    vi.fn(),
  );
  expect(FakeXHR.latest.setRequestHeader).toHaveBeenCalledWith("X-MiniMax-Origin", "development");
  FakeXHR.latest.onload?.();
  await expect(promise).resolves.toMatchObject({ id: "long" });
});
it("上传原文件到独立入口，保留 CSRF、进度且不限制上传总时长", async () => {
  const progress = vi.fn();
  const file = new File(["audio"], "long.mp3");
  const promise = uploadAudioSource(file, "csrf", new AbortController().signal, progress);
  const xhr = FakeXHR.latest;
  expect(xhr.open).toHaveBeenCalledWith("POST", "/api/audio/source");
  expect(xhr.setRequestHeader).toHaveBeenCalledWith("X-CSRF-Token", "csrf");
  expect(xhr.timeout).toBe(0);
  expect((xhr.send.mock.calls[0][0] as FormData).get("file")).toBe(file);
  xhr.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 } as ProgressEvent);
  expect(progress).toHaveBeenCalledWith({ phase: "upload", percent: 50 });
  xhr.onload?.();
  await expect(promise).resolves.toMatchObject({ id: "long", duration: 600 });
});
it("取消会终止请求，已取消信号不发送文件", async () => {
  const abort = new AbortController();
  const promise = uploadAudioSource(new File([], "a.wav"), null, abort.signal, vi.fn());
  abort.abort();
  await expect(promise).rejects.toMatchObject({ name: "AbortError" });
  expect(FakeXHR.latest.abort).toHaveBeenCalledOnce();
  await expect(
    uploadAudioSource(new File([], "a.wav"), null, abort.signal, vi.fn()),
  ).rejects.toMatchObject({ name: "AbortError" });
});
it.each(["onerror", "ontimeout"] as const)("%s 明确失败而非成功", async (event) => {
  const promise = uploadAudioSource(
    new File([], "a.wav"),
    null,
    new AbortController().signal,
    vi.fn(),
  );
  FakeXHR.latest[event]?.();
  await expect(promise).rejects.toThrow(event === "onerror" ? /网络/ : /超时/);
});
it("保留服务端错误，401 通知重新登录，非 JSON 成功不接受", async () => {
  const auth = vi.fn();
  window.addEventListener("studio-auth-required", auth);
  const promise = uploadAudioSource(
    new File([], "a.wav"),
    "csrf",
    new AbortController().signal,
    vi.fn(),
  );
  FakeXHR.latest.status = 401;
  FakeXHR.latest.responseText = '{"detail":"需要登录"}';
  FakeXHR.latest.onload?.();
  await expect(promise).rejects.toMatchObject({ status: 401, message: "需要登录" });
  expect(auth).toHaveBeenCalledOnce();
  window.removeEventListener("studio-auth-required", auth);
  const bad = uploadAudioSource(new File([], "a.wav"), null, new AbortController().signal, vi.fn());
  FakeXHR.latest.responseText = "proxy html";
  FakeXHR.latest.onload?.();
  await expect(bad).rejects.toThrow(/响应/);
});
