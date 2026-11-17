import { afterEach, expect, it, vi } from "vitest";
import { request } from "./api";

afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});
it("开发模式在提交和上传时携带明确来源，普通使用不标为开发", async () => {
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async () => Response.json({}));
  await request("/jobs", "csrf", { method: "POST", body: "{}" });
  expect(new Headers(api.mock.calls[0][1]?.headers).get("X-MiniMax-Origin")).toBeNull();
  sessionStorage.setItem("minimax.origin", "development");
  await request("/files", "csrf", { method: "POST", body: new FormData() });
  expect(new Headers(api.mock.calls[1][1]?.headers).get("X-MiniMax-Origin")).toBe("development");
});
it("保留后端失败说明，不把 HTTP 错误当成功", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    Response.json({ detail: "图片被其他任务引用" }, { status: 409 }),
  );
  await expect(request("/files/a/delete", "csrf", { method: "POST" })).rejects.toThrow(
    "图片被其他任务引用",
  );
});
it("接受无响应体的退出登录响应", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
  await expect(request("/logout", "csrf", { method: "POST" })).resolves.toBeUndefined();
});
