import { afterEach, expect, it, vi } from "vitest";
import { request } from "./api";

afterEach(() => vi.restoreAllMocks());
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
